"""v4 交接、动量否决、严格折让和分支预算，全部在内存或独立临时目录中验收。"""

from copy import deepcopy
from pathlib import Path
from shutil import copytree
import json
import math
import numpy as np
import pandas as pd
import pytest

from config import a21337 as cfg
from online.a21337 import (
    archive,
    checks,
    cli,
    model,
    portfolio as pf,
    preopen,
    provider as src,
    report,
    service,
    sizing,
    snapshot,
)
from tests.test_a21337_group_selection import features, market
from tests.test_a21337_safeguards import history as lifecycle

BRIDGE = Path(__file__).parent / "fixtures/bridge"
DAY = "20270302"
CODE = "600001.SH"


def panel(ma=5.0, *, leader=True, day=DAY):
    values = features()
    values[:, 12] = [ma, 7.0, 7.0, 7.0]
    return model.Panel(
        day,
        np.array([CODE, "600002.SH", "600003.SH", "600004.SH"]),
        np.array(list("甲乙丙丁")),
        values,
        np.ones(4, bool),
        np.full((4, 12), -1),
        market(above20=0.5 if leader else 0.49),
    )


def prior(count=12, gain=-0.01, leg=2903):
    memory = sizing.empty()
    memory[str(leg)] = [[f"202701{i:02}", gain] for i in range(1, count + 1)]
    return memory, dict(pf.empty(), closed=count, won=count if gain > 0 else 0)


def test_historical_contract_and_no_history_warm_start():
    assert cfg.FINGERPRINT == "bf664a9aff884408"
    assert cfg.RULE_PROFILE == "a21337_limit_v4" and cfg.EFFECTIVE == "20261218"
    assert cli.status()["profile"] == "a21337_gh45"
    assert cli.status()["fingerprint"] != cfg.FINGERPRINT
    assert cfg.LEADER.cap == -50 and cfg.BREAKOUT.cap == 0
    assert cfg.ORIGIN == "20261216" and cfg.PREVIOUS_DAY == "20261217"
    with pytest.raises(src.InputError):
        model.decide(panel(), {}, pf.empty())
    last = archive.read(BRIDGE, "plan", cfg.PREVIOUS_DAY)
    assert sizing.advance(last, cfg.EFFECTIVE, [], pf.empty()) == sizing.empty()
    for name, value in (
        ("sha256", "bad"),
        ("input_sha256", "bad"),
        ("orders", [{}]),
        ("next_day", "20261221"),
    ):
        with pytest.raises(src.InputError):
            sizing.advance(dict(last, **{name: value}), cfg.EFFECTIVE, [], pf.empty())


@pytest.mark.parametrize(
    "ma,approved", [(4.999999, False), (5.0, True), (5.000001, True)]
)
def test_veto_after_first_never_substitutes_or_changes_branch(ma, approved):
    decision = model.decide(panel(ma), {}, pf.empty(), history=sizing.empty())
    assert decision["has_buy"] is approved
    assert decision["side"] == 2903 and decision["first_ma5"] == ma
    assert decision["funnel_counts"]["technical"] == 4
    assert decision["code"] == (CODE if approved else "")
    if not approved:
        assert "不递补" in decision["reason"]
    # 已知风险先从股票池剔除。这里第二名成为合格池的第一名。
    allowed = model.decide(panel(ma), {CODE: []}, pf.empty(), history=sizing.empty())
    assert allowed["code"] == "600002.SH"
    fallback = model.decide(
        panel(2.0, leader=False), {}, pf.empty(), history=sizing.empty()
    )
    assert fallback["has_buy"] and fallback["orders"][0]["cap_bp"] == 0
    old = model.decide(panel(2.0, day="20261217"), {}, pf.empty())
    assert old["has_buy"] and old["orders"][0]["cap_bp"] == 0 and "history" not in old


def test_funnel_rows_show_layer_constraints_and_last_nonzero_stocks():
    d = model.decide(panel(), {}, pf.empty(), history=sizing.empty())
    d.update(
        kind="plan",
        date=DAY,
        rule=cfg.RULE_PROFILE,
        fingerprint=cfg.FINGERPRINT,
        sha256="0" * 64,
    )
    rows = report.funnel_rows(d)
    assert all(row[0] == d["date"] for row in rows)
    assert [row[1] for row in rows] == [
        "分支判断",
        "基础池",
        "风险后",
        "基础量价后",
        "同群后",
        "条件后",
        "市场门后",
        "排序层",
        "v4新门槛",
        "最终买单",
    ]
    assert all(row[2] for row in rows)
    names = {
        "base": "基础池",
        "allowed": "风险后",
        "liquid": "基础量价后",
        "group": "同群后",
        "technical": "条件后",
        "market": "市场门后",
        "final": "最终买单",
    }
    last_row = next(row for row in rows if row[1] == names[d["funnel_last"]])
    assert last_row[5] != "—" and "最后非0层" in last_row[6]
    assert all(row[5] == "—" for row in rows if row is not last_row)


@pytest.mark.parametrize(
    "ref,bid", [(1000, 994), (1001, 995), (1200, 1193), (990, 985), (998, 993)]
)
def test_strict_fen_rounding_morning_and_reporting(ref, bid):
    h, book = prior()
    d = model.decide(panel(), {}, book, history=h)
    order = d["orders"][0]
    assert pf.limit_price(ref, round(0.9 * ref), round(1.1 * ref), -50) == bid
    assert bid * 10000 < ref * 9950 <= (bid + 1) * 10000
    master = pd.DataFrame(
        [dict(name="样例", list_date="20000101", delist_date="")], index=[CODE]
    )
    limits = pd.DataFrame(
        [
            dict(
                pre_close=ref / 100,
                down_limit=round(0.9 * ref) / 100,
                up_limit=round(1.1 * ref) / 100,
            )
        ],
        index=[CODE],
    )
    q = preopen.order_check(
        order, DAY, master, pd.DataFrame(), limits, pd.DataFrame(), {}
    )
    assert q["approved"] and q["limit_fen"] == bid and q["budget"] == 0.25
    text = report.tomorrow(dict(d, account=book))
    assert "99.50%" in text and "25.00%" in text
    assert "减 0.01" not in text


@pytest.mark.parametrize(
    "n,gain,bp",
    [
        (0, -0.1, 5000),
        (11, -0.2, 5000),
        (12, 0.0, 5000),
        (12, -1e-14, 5000),
        (12, -0.001, 2500),
        (12, 0.02, 5000),
    ],
)
def test_budget_only_depends_on_completed_same_branch(n, gain, bp):
    h, b = prior(n, gain)
    decision = model.decide(panel(), {}, b, history=h)
    assert decision["budget_bp"] == bp and decision["orders"][0]["budget"] == bp / 10000
    other = model.decide(panel(4.0, leader=False), {}, b, history=h)
    assert other["budget_bp"] == 5000 and other["rolling_return"] is None
    if n == 12:
        assert decision["rolling_return"] == pytest.approx((1 + gain) ** n - 1)


def test_compounding_and_ledger_rollover_after_sale():
    h, b = prior(12, 0.0)
    h["2903"][0][1] = 0.1
    h["2903"][1][1] = -0.1
    assert sizing.budget(h, 2903)[0] == 2500
    pos = dict(
        code=CODE,
        branch=cfg.LEADER.name,
        entry_day="20270224",
        trigger="20270301",
        exit_reason="持有到期",
        cost=10.0,
        units=0.05,
    )
    last = dict(
        date="20270301",
        next_day=DAY,
        account=dict(b, cash=0.5, positions=[pos]),
        history=h,
    )
    evt = dict(
        kind="模型卖出", code=CODE, entry_day=pos["entry_day"], day=DAY, gain=0.2
    )
    book = dict(pf.empty(), closed=13, cash=1.1, nav=1.1, high=1.1, won=2)
    after = sizing.advance(last, DAY, [evt], book)
    assert after["2903"] == h["2903"][1:] + [[DAY, 0.2]]
    assert not after["1277"] and sizing.budget(after, 2903)[0] == 5000
    assert h["2903"][0][1] == 0.1
    assert sizing.advance(last, DAY, [{"kind": "延卖"}], last["account"]) == h
    for wrong in ({"gain": 0.19}, {"day": "20270303"}, {"code": "600002.SH"}):
        with pytest.raises(src.InputError):
            sizing.advance(last, DAY, [dict(evt, **wrong)], book)


@pytest.mark.parametrize(
    "flag", ["duplicate", "future", "nan", "branch", "extra", "missing", "wrong_size"]
)
def test_malformed_history_never_resets_budget(flag):
    h, b = prior()
    if flag == "future":
        h["2903"][-1][0] = "20270303"
    if flag == "duplicate":
        h["2903"][-1][0] = "20270101"
    if flag == "nan":
        h["2903"][-1][1] = math.nan
    if flag == "branch":
        del h["1277"]
    if flag == "extra":
        h["2903"].append([DAY, 0.01])
    if flag == "missing":
        h["2903"].pop()
    if flag == "wrong_size":
        b["closed"] = 0
    with pytest.raises(src.InputError):
        model.decide(panel(), {}, b, history=h)


def test_history_changes_rejected_even_when_archive_hash_is_recomputed(
    tmp_path, monkeypatch
):
    dates, invoke, live = lifecycle(tmp_path, monkeypatch)
    for d in dates[1:7]:
        invoke("morning", d)
        plan = invoke("plan", d)
    assert plan["history"]["1277"] == [[dates[6], plan["events"][0]["gain"]]]
    assert plan["history"]["2903"] == []
    plan.pop("sha256")
    plan["history"]["1277"][0][1] = 0.0
    path = archive.address(live, "plan", dates[6])
    src.store(path, dict(plan, sha256=archive.hash_record(plan)))
    with pytest.raises(src.InputError, match="不连续"):
        archive.inspect_chain(live)


def test_audit_counts_v4_first_once_and_excludes_same_day_v3(tmp_path, monkeypatch):
    dates, invoke, live = lifecycle(tmp_path, monkeypatch)
    cache = tmp_path / "cache"

    def reopen(folder, day):
        assert folder == cache
        cal = src.calendar(None, day)
        return cal, snapshot.collect(None, cal, folder)

    # 行情与日历来自同一个六日样本，其余步骤复用正式回放与账务检查。
    monkeypatch.setattr(snapshot, "reopen", reopen)
    audit = service.audit(live=live, cache=cache)
    assert audit["performance"]["total"]["trading_days"] == 1
    assert audit["active_performance"]["total"]["trading_days"] == 1
    assert audit["active_performance"]["annual"]["2026"]["begin"] == cfg.FIRST_RUN
    for day in dates[1:7]:
        invoke("morning", day)
        invoke("plan", day)
    audit = service.audit(live=live, cache=cache)
    assert audit["performance"]["total"]["trading_days"] == 7
    active = audit["active_performance"]
    assert active["profile"] == cfg.RULE_PROFILE
    assert active["total"] == active["annual"]["2026"]
    stats = active["total"]
    assert stats["begin"] == cfg.FIRST_RUN and stats["trading_days"] == 7
    assert stats["model_buys"] == stats["closed"] == 1
    assert stats["deferred_sales"] == 3 and stats["win_rate"] == 0
    assert stats["closing_nav"] == pytest.approx(audit["model_nav"])


def test_archived_version_cannot_be_reissued_or_renamed(tmp_path):
    live = copytree(BRIDGE, tmp_path / "live")
    assert archive.inspect_chain(live)["verified_plans"] == 1
    first = archive.read(live, "plan", cfg.FIRST_RUN)
    assert first["sha256"] == cfg.FIRST_RUN_SHA
    h = archive._read_v3_plan(live)
    with pytest.raises(src.InputError):
        report.publish(h)
    with pytest.raises(src.InputError):
        service.sync(
            "morning",
            cfg.FIRST_RUN,
            lambda d: pytest.fail("不得补发旧版"),
            live=live,
            cache=tmp_path,
        )
    for original in (h, first):
        with pytest.raises(src.InputError):
            archive.commit(live, original)
    path = archive.address(live, "plan", cfg.FIRST_RUN)
    assert path == archive.first_run_path(live)
    for altered in (h, dict(first, reason="人为修改")):
        altered.pop("sha256")
        src.store(path, dict(altered, sha256=archive.hash_record(altered)))
        with pytest.raises(src.InputError, match="首次运行"):
            archive.inspect_chain(live)
    path.unlink()
    with pytest.raises(src.InputError, match="缺少"):
        archive.read(live, "plan", cfg.FIRST_RUN)
    with pytest.raises(src.InputError, match="缺少"):
        archive.inspect_chain(live)
    src.store(path, first)
    h["reason"] = "人为修改"
    src.store(
        live / cfg.V3_VERSION / path.name,
        dict(h, sha256=archive.hash_record(h)),
    )
    with pytest.raises(src.InputError, match="交接"):
        archive.inspect_chain(live)


def test_active_state_checks_order_budget_cap_and_veto():
    h, book = prior()
    d = model.decide(panel(), {}, book, history=h)
    data = dict(d, date=DAY, signal_day=DAY, next_day="20270303", account=book)
    assert checks.state(data) == book
    for name, value in (
        ("budget_bp", 5000),
        ("first_ma5", 4.0),
        ("rolling_return", 0.0),
    ):
        with pytest.raises(src.InputError):
            checks.state(dict(data, **{name: value}))
    for name, value in (("cap_bp", 0), ("budget", 0.5)):
        copy = deepcopy(data)
        copy["orders"][0][name] = value
        with pytest.raises(src.InputError):
            checks.state(copy)


def test_release_reuses_only_pinned_v3_quotes():
    path = src.CACHE / "snapshot" / cfg.PREVIOUS_DAY / "manifest.json"
    if not path.exists():
        pytest.skip("本地未安装 17 日正式快照")
    last = archive.read(BRIDGE, "plan", cfg.PREVIOUS_DAY)
    days = sorted(json.loads(path.read_bytes())["quotes"]) + [cfg.EFFECTIVE]
    cal = dict(previous=cfg.PREVIOUS_DAY, day=cfg.EFFECTIVE, sessions=days)
    pinned = snapshot.previous_quotes(src.CACHE, cal, last)
    assert list(pinned) == days[1:-1]
    assert len(pinned) == 95
    with pytest.raises(src.InputError):
        snapshot.previous_quotes(src.CACHE, cal, dict(last, input_sha256="0" * 64))
