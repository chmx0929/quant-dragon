"""只读原件、隔离副本和内存飞书，用合成后续交易日检验整条执行链。"""

from __future__ import annotations

from copy import deepcopy
import csv
from datetime import datetime
import json
from pathlib import Path
from shutil import copy2, copytree
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd
import pytest

from config import a21337_gh45 as cfg
from online.a21337 import (
    archive,
    model,
    preopen,
    prints,
    provider as src,
    report as old,
    risk,
    snapshot,
)
from online.a21337.gh45 import chain, closing, journal, morning, report, seed, service
from tests.test_a21337_feishu_contract import Workbook
from tests.test_a21337_group_selection import features

FIRST = cfg.FIRST_RUN
A = "002213.SZ"
DAYS = "20261218 20261221 20261222 20261223 20261224 20261225 20261228 20261229 20261230 20261231 20270104".split()


def stamp(day, h, m=0, s=1):
    return datetime.strptime(day, "%Y%m%d").replace(
        hour=h, minute=m, second=s, tzinfo=src.SH
    )


@pytest.fixture(scope="module")
def originals(tmp_path_factory):
    # pytest 在测试结束后默认保留多轮目录。行情副本只在当前模块内使用，结束即释放。
    with TemporaryDirectory(dir=tmp_path_factory.mktemp("gh45_launch")) as root:
        yield copy_originals(Path(root))


def copy_originals(root):
    first_source = seed.directory(src.CACHE) / "source.json"
    if not first_source.is_file():
        pytest.skip("无本机原始市场预热")
    live, cache = root / "live", root / "cache"
    for v in ("limit_v4", "limit_v3"):
        copytree(src.LIVE / v, live / v)
    copy2(src.LIVE / "plan_20261216.json", live)
    copytree(
        src.CACHE / "quotes",
        cache / "quotes",
        ignore=lambda p, n: [k for k in n if k[:8] > FIRST],
    )
    for day in ("20261216", "20261217", "20261218"):
        copytree(src.CACHE / "snapshot" / day, cache / "snapshot" / day)
    seed.directory(cache).mkdir(parents=True)
    copy2(first_source, seed.directory(cache))
    copy2(seed.directory(src.CACHE) / "warm.json", seed.directory(cache))
    copy2(seed.directory(src.CACHE) / "eligibility.json", seed.directory(cache))
    seed.read(cache, verify=True)
    copytree(closing.material(src.CACHE, FIRST), closing.material(cache, FIRST))
    (live / cfg.VERSION).mkdir()
    copy2(journal.path(src.LIVE, "plan", FIRST), live / cfg.VERSION)
    assert journal.read(live, "plan", FIRST)["sha256"] == cfg.FIRST_SHA
    return live, cache


@pytest.fixture
def sandbox(originals, tmp_path, monkeypatch):
    # 每例隔离可写快照，避免篡改单测改到真实原件或下一个用例。
    with TemporaryDirectory(dir=tmp_path) as root:
        yield clone(originals, Path(root), monkeypatch)


def clone(originals, tmp_path, monkeypatch):
    origin, market = originals
    live = tmp_path / "live"
    cache = tmp_path / "cache"
    copytree(origin, live)
    copytree(market, cache)
    monkeypatch.setattr(src, "LIVE", live)
    monkeypatch.setattr(src, "CACHE", cache)
    monkeypatch.setattr(src, "client", lambda: pytest.fail("禁止联网"))
    return live, cache


def test_first_is_immutable_and_same_day_funnel_replaced_only_once(
    sandbox, monkeypatch
):
    live, cache = sandbox
    wb = Workbook(monkeypatch)
    parent, receipt = journal.handoff(live)
    current = journal.read(live, "plan", FIRST)
    assert (
        current["previous_sha256"] == parent["sha256"]
        and current["morning_sha256"] == receipt["sha256"]
    )
    assert not current["orders"] and not current["account"]["positions"]
    assert current["regime"]["mature"] == 31 and current["market"]["limit_up"] == 50
    assert current["funnel_counts"]["technical"] == len(current["funnel_stocks"]) == 5
    assert (
        current["funnel_counts"]["final"] == 0 and current["funnel_last"] == "technical"
    )
    assert current["allocation"]["prior20"] and not current["allocation"]["reset"]
    with Path("docs/GH45_FUNNEL_20261218.csv").open(
        encoding="utf-8-sig", newline=""
    ) as file:
        assert list(csv.reader(file)) == [old.FUNNEL_COLUMNS, *report.funnel(current)]
    assert current["memory"]["amounts"] == []
    assert all(
        not rows
        for w in current["account"]["wallets"].values()
        for rows in w["history"].values()
    )
    for title, cols, values in old.tables(parent):
        wb.tabs[title] = (
            [cols, *values] if "漏斗" in title else [cols, [str(i) for i in values]]
        )
    wb.tabs["限价晨核2026"] = [old.tables(receipt)[0][1]]
    before = deepcopy(wb.tabs)

    def push():
        return service.sync("plan", FIRST, report.publish, live=live, cache=cache)

    assert push()["sha256"] == current["sha256"]
    assert push()["sha256"] == current["sha256"]
    assert wb.writes == ["限价计划2026", "限价持仓2026", "限价漏斗2026"]
    for tab in ("限价计划2026", "限价持仓2026"):
        assert (
            wb.tabs[tab][:-1] == before[tab]
            and wb.tabs[tab][-1][0] == "plan_20261218_gh45"
        )
    title = "限价漏斗2026"
    assert wb.tabs[title] == [old.FUNNEL_COLUMNS, *report.funnel(current)]
    assert wb.tabs["v4回测逐笔"] == before["v4回测逐笔"]
    wb.tabs[title][2][4] = "改动"
    with pytest.raises(src.InputError, match="冲突"):
        report.publish(current)
    with pytest.raises(src.InputError):
        report.publish(dict(current, mode="preview"))
    with pytest.raises(src.InputError):
        report.publish(parent)
    assert not hasattr(service, "initialize") and not hasattr(seed, "collect")
    with pytest.raises(src.InputError, match="生效日"):
        service.execute(
            "plan", FIRST, live=live, cache=cache, now=lambda: stamp(FIRST, 21)
        )
    assert not journal.path(live, "morning", DAYS[1]).exists()
    assert not journal.path(live, "dispatch", DAYS[1]).exists()
    assert service.replay(FIRST, live, cache)["source_sha256"] == current["sha256"]


def test_cannot_rehash_history_or_drop_origin(sandbox):
    live, cache = sandbox
    target = journal.path(live, "plan", FIRST)
    record = json.loads(target.read_bytes())
    record.pop("sha256")
    record["account"]["wallets"]["fast"]["cash"] -= 0.05
    record["account"]["wallets"]["slow"]["cash"] += 0.05
    src.store(target, dict(**record, sha256=archive.hash_record(record)))
    with pytest.raises(src.InputError):
        chain.inspect(live, cache)
    target.unlink()
    with pytest.raises(src.InputError, match="首跑已封存"):
        journal.commit(live, record)
    with pytest.raises(src.InputError, match="缺失"):
        chain.inspect(live, cache)
    with pytest.raises(src.InputError):
        journal.path(live, "morning", FIRST)


def setup_market(monkeypatch, sandbox):
    """仍走真实日历拼接、报价滚动、凭据、风险并集、落盘与回放，仅替换接口和当晚候选截面。"""
    live, cache = sandbox
    old_cal, x = snapshot.reopen(cache, FIRST)
    raw = x.prices[FIRST]
    master = x.master
    calls = []

    def calendar(pro, d):
        i = DAYS.index(d)
        return dict(
            day=d,
            previous=DAYS[i - 1],
            next=DAYS[i + 1],
            sessions=old_cal["sessions"] + DAYS[1 : i + 1],
        )

    def frame(pro, d):
        q = raw.copy()
        q["day"] = d
        # 买入日收盘回落，次日封死跌停，之后复牌穿过跌停价。
        op, hi, lo, cl = 9.80, 10.20, 9.60, 10.00
        if d == DAYS[2]:
            cl, lo = 9.50, 9.45
        if d == DAYS[3]:
            cl = op = hi = lo = 9.0
        if d == DAYS[4]:
            op, cl, lo = 9.30, 9.85, 9.00
        q.loc[
            A,
            [
                "open",
                "high",
                "low",
                "close",
                "pre_close",
                "down_limit",
                "up_limit",
                "adj_factor",
                "pct_chg",
            ],
        ] = [op, hi, lo, cl, 10.0, 9.0, 11.0, 1.0, (cl / 10 - 1) * 100]
        q.loc[A, ["st", "halted"]] = [False, False]
        return q

    def refreshed(pro, d, k, fields):
        if k == "stock_st":
            return pd.DataFrame(index=["600000.SH"])
        return frame(pro, d)[["pre_close", "down_limit", "up_limit"]]

    def daily(pro, d, k, **kw):
        if k == "limit_list_d":
            return x.limits
        assert k == "suspend_d"
        return pd.DataFrame(columns=["suspend_timing"])

    def collect_risk(pro, cal, phase, cache, candidates=()):
        d = cal["day"]
        result = dict(
            x.feed, day=d, phase=phase, through=d if phase == "morning" else cal["next"]
        )
        if candidates:
            calls.append(list(candidates))
            assert candidates == [A]
            result = risk.merge_issuer(
                result, dict(code=A, day=d, announcements=0, news=[], unlocks=[])
            )
        return result

    def evidence(pro, d, prices):
        op = float(prices.at[A, "open"])
        return dict(
            day=d,
            source="stk_auction",
            matched=[A],
            warning="",
            covered=5200,
            evidence=[[A, op, 100.0, 100.0 * op]],
        )

    real_build = model.build

    def build(cal, prices, master, limits, **kw):
        if cal["day"] <= FIRST:
            return real_build(cal, prices, master, limits, **kw)
        p = prices[cal["day"]].reindex(master.index)
        ids = master.index.to_numpy()
        valid = (
            p.st.eq(False)
            & p.close.notna()
            & p.halted.eq(False)
            & p.up_limit.lt(99999)
            & p.down_limit.gt(0)
        ).to_numpy()
        f = np.zeros((len(ids), 36), dtype="f4")
        f[master.index.get_loc(A)] = features()[0]
        market = dict(
            above20=0.4,
            advance=0.65 if cal["day"] == DAYS[1] else 0.3,
            market_vol=1.25,
            positive=3400,
            negative=1800,
            highest=5,
            limit_up=50,
            sentiment=53,
            broken=20,
        )
        return model.Panel(
            cal["day"],
            ids,
            master.name.to_numpy(),
            f,
            valid,
            np.full((len(ids), 12), -1),
            market,
        )

    monkeypatch.setattr(src, "calendar", calendar)
    monkeypatch.setattr(src, "day_frame", frame)
    monkeypatch.setattr(src, "master", lambda *args: master)
    monkeypatch.setattr(src, "one_day", daily)
    monkeypatch.setattr(preopen, "refreshed", refreshed)
    monkeypatch.setattr(prints, "collect", evidence)
    monkeypatch.setattr(risk, "load_risk", collect_risk)
    monkeypatch.setattr(model, "build", build)
    monkeypatch.setattr(
        seed,
        "index_rows",
        lambda pro, ds: {
            d: dict(day=d, code="000001.SH", pre_close=3600.0, close=3610.0) for d in ds
        },
    )
    monkeypatch.setattr(src, "query", lambda *a, **kw: pytest.fail("不允许联网"))

    def invoke(kind, i, publish=report.publish, clock=None, preview=False):
        day = DAYS[i]
        return service.execute(
            kind,
            day,
            live=live,
            cache=cache,
            pro=object(),
            preview=preview,
            publish=publish,
            now=clock or (lambda: stamp(day, 9 if kind == "morning" else 20)),
        )

    return invoke, calls


def test_chain_open_through_sell_retries_and_feishu(monkeypatch, sandbox):
    wb = Workbook(monkeypatch)
    live, cache = sandbox
    invoke, calls = setup_market(monkeypatch, sandbox)
    first = journal.read(live, "plan", FIRST)
    preview = invoke("morning", 1, preview=True)
    assert preview["mode"] == "preview" and not wb.writes
    day1 = invoke("morning", 1)
    assert (
        day1["previous_sha256"] == first["sha256"]
        and day1["decision"] == "无候选，空仓"
    )
    assert not journal.path(live, "dispatch", DAYS[1]).exists()
    source = f"plan_20261218_gh45 · {cfg.FIRST_SHA[:16]}"
    assert wb.tabs["限价晨核2026"][-1][1] == source and source in report.summary(day1)
    plan = invoke("plan", 1)
    assert len(plan["orders"]) == 2 and plan["funnel_counts"]["final"] == 1
    assert all(o["code"] == A for o in plan["orders"])
    assert plan["account"]["nav"] == 1.0
    assert invoke("plan", 1) == plan
    assert (
        json.loads((cache / "snapshot" / DAYS[1] / "manifest.json").read_bytes())[
            "profile"
        ]
        == cfg.RULE_PROFILE
    )
    assert (
        "快侧" in wb.tabs["限价计划2026"][-1][14]
        and "慢侧" in wb.tabs["限价计划2026"][-1][14]
    )
    wb.fail_after_write = "限价晨核2026"
    with pytest.raises(src.InputError, match="飞书"):
        invoke("morning", 2)
    assert not journal.path(live, "dispatch", DAYS[2]).exists()
    receipt = invoke("morning", 2)
    assert [d["limit_fen"] for d in receipt["decisions"]] == [995, 994] and calls == [
        [A]
    ]
    proof = journal.dispatch(live, DAYS[2], receipt)
    assert (
        proof
        and invoke("morning", 2) == receipt
        and journal.dispatch(live, DAYS[2], receipt) == proof
    )
    entries = invoke("plan", 2)
    assert len(entries["account"]["positions"]) == 2 and entries["has_sell"]
    assert all(
        e["price"] == 9.8 and e["evidence"] == "开盘竞价" for e in entries["events"]
    )
    assert entries["dispatch_sha256"] == proof and entries["account"]["closed"] == 0
    assert all(
        x["due"] == DAYS[3]
        for p in entries["account"]["positions"]
        for x in p["pieces"]
    )
    assert all(o["limit_fen"] == 900 for o in invoke("morning", 3)["exits"])
    held = invoke("plan", 3)
    assert len(held["events"]) == 2 and all(e["kind"] == "延卖" for e in held["events"])
    assert all(p["pieces"][0]["waited"] == 1 for p in held["account"]["positions"])
    assert not held["orders"] and held["account"]["closed"] == 0
    details = chain.inspect(live, cache).status()
    assert details["pending_exit"] and not details["next_orders"]
    for w in cfg.SIDES:
        pending = details["wallet_status"][w]["position"]
        assert pending["remaining"] == 1 and pending["pieces"][0]["due"] == DAYS[3]
    assert "余量已全部转待卖" in report.summary(held)
    invoke("morning", 4)
    done = invoke("plan", 4)
    assert (
        done["account"]["closed"] == 1
        and done["account"]["won"] == 0
        and not done["account"]["positions"]
    )
    assert all(
        len(w["history"]["1277"]) == 1 and not w["history"]["2903"]
        for w in done["account"]["wallets"].values()
    )
    assert len([e for e in done["events"] if "group_return" in e]) == 1
    assert (
        "模型卖出" in wb.tabs["限价持仓2026"][-1][1]
        and wb.tabs["限价持仓2026"][-1][6] == "1"
    )
    assert [
        len(wb.tabs["限价" + name + "2026"]) for name in ("晨核", "计划", "持仓")
    ] == [5, 5, 5]
    assert {r[0] for r in wb.tabs["限价漏斗2026"][1:]} == {DAYS[4]}
    assert not journal.path(live, "morning", DAYS[5]).exists()
    assert chain.inspect(live, cache, full=True).confirmed == 3
    assert service.replay(DAYS[4], live, cache)["source_sha256"] == done["sha256"]
    path = morning.material(cache, DAYS[2])
    source = json.loads(path.read_bytes())
    source["limits"][0]["pre_close"] = 9.0
    src.store(path, source)
    with pytest.raises(src.InputError, match="晨核"):
        chain.inspect(live, cache)


def test_late_return_and_sync_never_create_dispatch(monkeypatch, sandbox):
    wb = Workbook(monkeypatch)
    live, cache = sandbox
    invoke, _ = setup_market(monkeypatch, sandbox)
    invoke("morning", 1)
    invoke("plan", 1)
    with pytest.raises(src.InputError, match="禁止跳过"):
        invoke("morning", 2, publish=None)
    assert not journal.path(live, "morning", DAYS[2]).exists()
    now = [stamp(DAYS[2], 9, 22, 56)]

    def late(data):
        sha = report.publish(data)
        now[0] = stamp(DAYS[2], 9, 23, 0)
        return sha

    with pytest.raises(src.InputError, match="09:23"):
        invoke("morning", 2, late, lambda: now[0])
    with pytest.raises(src.InputError, match="09:23"):
        invoke("morning", 2, clock=lambda: now[0])
    assert wb.tabs["限价晨核2026"][-1][0].endswith("_gh45")

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return stamp(DAYS[2], 12)

    monkeypatch.setattr(service, "datetime", Clock)
    service.sync("morning", DAYS[2], report.publish, live=live, cache=cache)
    assert not journal.path(live, "dispatch", DAYS[2]).exists()
    d = invoke("plan", 2)
    assert "取消新增" in d["warning"] and all(e["kind"] == "取消" for e in d["events"])
    assert not d["account"]["positions"] and d["account"]["nav"] == 1
    assert chain.inspect(live, cache).missing == [DAYS[2]]
    with pytest.raises(src.InputError):
        invoke("morning", 2)
    with pytest.raises(src.InputError, match="前序"):
        invoke("morning", 4)


def test_switch_against_full_prelaunch_sheet_backup(monkeypatch, sandbox):
    """按 19 日备份的四张年度表和只读研究页核对。全程不访问飞书。"""
    path = Path("artifacts/feishu_correction_20261219/after_all_tabs.json")
    if not path.exists():
        pytest.skip("仅在本机有完整的飞书纠正凭据")
    live, cache = sandbox
    wb = Workbook(monkeypatch)
    snapshot = json.loads(path.read_bytes())["rows"]
    wb.tabs = {title: [r for r in sheet if any(r)] for title, sheet in snapshot.items()}
    before = deepcopy(wb.tabs)
    data = journal.read(live, "plan", FIRST)
    assert report.publish(data) == cfg.FIRST_SHA
    assert report.publish(data) == cfg.FIRST_SHA
    assert wb.writes == ["限价计划2026", "限价持仓2026", "限价漏斗2026"]
    for title in ("限价计划2026", "限价持仓2026"):
        assert wb.tabs[title][:-1] == before[title]
        assert (
            wb.tabs[title][-1][0] == "plan_20261218_gh45"
            and wb.tabs[title][-1][-1] == cfg.FIRST_SHA[:16]
        )
    for title in ("限价晨核2026", "v4回测逐笔"):
        assert wb.tabs[title] == before[title]
    assert wb.tabs["限价漏斗2026"] == [old.FUNNEL_COLUMNS, *report.funnel(data)]
    invoke, _ = setup_market(monkeypatch, sandbox)
    invoke("morning", 1)
    assert wb.tabs["限价晨核2026"][:-1] == before["限价晨核2026"]
    assert wb.tabs["限价晨核2026"][-1][0] == "morning_20261221_gh45"
    invoke("plan", 1)
    changed = deepcopy(wb.tabs)
    # 旧日补表绝不能回滚最新一期，甚至不能用旧日填空。
    assert (
        service.sync("plan", FIRST, report.publish, live=live, cache=cache)["sha256"]
        == cfg.FIRST_SHA
    )
    assert wb.tabs == changed
    wb.tabs["限价漏斗2026"] = []
    report.publish(data)
    assert wb.tabs["限价漏斗2026"] == []


def test_sale_only_late_local_readback_and_omitted_morning(sandbox, monkeypatch):
    """只有待卖也必须确认。写本地确认后才发现超时，不能在结算时偷用。"""
    live, cache = sandbox
    wb = Workbook(monkeypatch)
    invoke, _ = setup_market(monkeypatch, sandbox)
    for i in (1, 2):
        invoke("morning", i)
        invoke("plan", i)
    dispatch = journal.path(live, "dispatch", DAYS[3])
    pending = dispatch.with_suffix(".pending")

    def late_clock():
        return (
            stamp(DAYS[3], 9, 23, 0) if dispatch.exists() else stamp(DAYS[3], 9, 22, 59)
        )

    with pytest.raises(src.InputError, match="09:23"):
        invoke("morning", 3, clock=late_clock)
    assert pending.is_file() and not dispatch.exists()
    assert wb.tabs["限价晨核2026"][-1][0] == f"morning_{DAYS[3]}_gh45"
    first_delayed = invoke("plan", 3)
    assert "09:23" in first_delayed["warning"]
    assert all(
        e["kind"] == "延卖" and "缺少有效晨核" in e["why"]
        for e in first_delayed["events"]
    )
    # 24 日价格本可穿过卖价，缺失晨核时必须延续两份原队列。
    skipped = invoke("plan", 4)
    assert skipped["has_sell"] and "缺少本日晨核" in skipped["warning"]
    assert skipped["account"]["cash"] == first_delayed["account"]["cash"]
    assert not skipped["dispatch_sha256"] and not skipped["morning_sha256"]
    assert not journal.path(live, "morning", DAYS[4]).is_file()
    ok = invoke("morning", 5)
    assert not ok["approved"] and all(
        x["submit"] and x["due"] == DAYS[3] and x["waited"] == 2 for x in ok["exits"]
    )
    done = invoke("plan", 5)
    assert done["account"]["closed"] == 1 and not done["has_sell"]
    audit = service.audit(live=live, cache=cache)
    assert audit["missing_dispatches"] == [DAYS[3]] and audit["missing_mornings"] == [
        DAYS[4]
    ]
    assert (
        audit["confirmed_dispatches"] == 2
        and audit["performance"]["total"]["closed"] == 1
    )
    assert all(s["position"] is None for s in audit["wallet_status"].values())


def test_bootstrap_rehash_cannot_change_formal_history(sandbox):
    live, cache = sandbox
    path = seed.directory(cache) / "warm.json"
    d = json.loads(path.read_bytes())
    d.pop("sha256")
    d["memory"]["amounts"] = [["20261215", 123]]
    src.store(path, dict(**d, sha256=archive.hash_record(d)))
    with pytest.raises(src.InputError, match="市场预热"):
        chain.inspect(live, cache)


def test_restricted_history_rolls_from_supplement_only(sandbox):
    """交接前的旧档按原面板核账，21 日以修正历史开局。与封存研究面板逐日逐列交叉核查。"""
    from online.a21337.gh45 import eligibility
    from .__main__ import load
    from .parallel import rows

    live, cache = sandbox
    doc = eligibility.read(cache)
    delta = doc["adjustment"]
    assert len(delta["observations"]) == 60 and delta["reduced_pool"] == 162
    assert len(delta["changed_groups"]) == 29
    first = journal.read(live, "plan", FIRST)
    assert first["regime"]["weak20"]["promotion"] == pytest.approx(28 / 240)
    assert delta["regime"]["weak20"]["promotion"] == pytest.approx(29 / 240)
    assert all(
        delta["regime"][k] == first["regime"][k]
        for k in ("m1", "m2", "m7", "cut", "calm", "skip", "mature")
    )
    assert "12.08%" in report.funnel(first)[-2][-1]
    revised = chain.inspect(live, cache).context
    ref = pd.DataFrame(rows(load()[0])).set_index("day")
    base = seed.read(cache)[0]
    before = pd.DataFrame(base["rows"]).set_index("day")
    # 18 日完整面板有 263 天。收盘后最早一天已正常移出，21 日只需 262 天前序。
    full = [delta["observations"].get(v["day"], v) for v in base["rows"]] + [
        base["first_row"]
    ]
    assert len(full) == cfg.PANEL_ROWS and full[1:] == revised["rows"]
    current = pd.DataFrame(full).set_index("day")
    dates = ref.index.intersection(current.index)
    assert (
        len(dates) == 253
        and (before.loc[dates, "pool"] != ref.loc[dates, "pool"]).sum() == 60
    )
    for k in current.columns:
        available = dates[current.loc[dates, k].notna()]
        assert len(available) == (11 if k == "highest" else 253)
        np.testing.assert_allclose(
            current.loc[available, k], ref.loc[available, k], atol=1e-9, rtol=0
        )
    assert list(revised["restricted"])[0] == "20261023"
    assert list(revised["restricted"])[-1] == "20261112"
    path = seed.directory(cache) / "eligibility.json"
    altered = json.loads(path.read_bytes())
    altered.pop("sha256")
    altered["adjustment"]["restricted"] = {}
    src.store(path, dict(**altered, sha256=archive.hash_record(altered)))
    with pytest.raises(src.InputError, match="整理期补充证据校验"):
        chain.inspect(live, cache)
    path.unlink()
    with pytest.raises(src.InputError, match="缺少 GH45 整理期"):
        chain.inspect(live, cache)


def test_harness_cli_real_arguments_with_offline_clock(monkeypatch, sandbox, capsys):
    """只在临时账和内存飞书中跑调度原样参数，含一次清单未发布与一次重复执行。"""
    from datetime import timedelta
    from online.a21337 import cli

    live, cache = sandbox
    assert all(not p.resolve().is_relative_to(src.ROOT / "data") for p in (live, cache))
    wb = Workbook(monkeypatch)
    _, requests = setup_market(monkeypatch, sandbox)
    now = [stamp("20261220", 23, 20)]

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            assert tz == src.SH
            return now[0]

    raw_execute, raw_sync = service.execute, service.sync
    execution = []

    def temporary(kind, day, *, preview, publish):
        assert not preview and publish is report.publish
        execution.append((kind, day))
        return raw_execute(
            kind,
            day,
            now=lambda: now[0],
            publish=publish,
            pro=object(),
            live=live,
            cache=cache,
        )

    def sync(kind, day, publish):
        return raw_sync(kind, day, publish, live=live, cache=cache)

    wait = preopen.wait_for_publication

    def elapse(seconds):
        now[0] += timedelta(seconds=seconds)

    refresh = preopen.refreshed
    pending = [True]

    def published(pro, d, k, fields):
        if pending[0] and k == "stock_st":
            pending[0] = False
            raise preopen.AwaitingMarketData("尚未发布")
        return refresh(pro, d, k, fields)

    monkeypatch.setattr(cli, "datetime", Clock)
    monkeypatch.setattr(service, "datetime", Clock)
    monkeypatch.setattr(service, "execute", temporary)
    monkeypatch.setattr(service, "sync", sync)
    monkeypatch.setattr(
        preopen,
        "wait_for_publication",
        lambda f: wait(f, clock=lambda: now[0], pause=elapse),
    )
    monkeypatch.setattr(preopen, "refreshed", published)
    assert cli.main(["sync", "--date", FIRST, "--kind", "plan"]) == 0
    assert json.loads(capsys.readouterr().out)["sha256"] == cfg.FIRST_SHA
    assert not execution and len(wb.writes) == 3
    for action, i, h in (("push", 1, 9), ("run", 1, 20), ("push", 2, 9)):
        now[0] = stamp(DAYS[i], h)
        assert cli.main([action, "--harness"]) == 0
        output = capsys.readouterr()
        assert (
            not output.err and cfg.RULE_PROFILE in output.out and DAYS[i] in output.out
        )
        if action == "push" and i == 1:
            assert "无候选，空仓" in output.out and "plan_20261218_gh45" in output.out
    assert now[0].strftime("%H%M%S") == "091950"
    assert requests == [[A]] and len(execution) == 4
    assert "9.95" in output.out and "9.94" in output.out
    assert len(wb.writes) == 8 and wb.tabs["v4回测逐笔"] == [["禁止修改"]]
    proof = journal.dispatch(live, DAYS[2], journal.read(live, "morning", DAYS[2]))
    assert proof and cli.main(["push", "--harness"]) == 0
    assert (
        journal.dispatch(live, DAYS[2], journal.read(live, "morning", DAYS[2])) == proof
    )
    assert len(wb.writes) == 8 and len(requests) == 1
    capsys.readouterr()
    # 截止后的重复调度不得重新发布可申报指令，也不能去掉已有的有效确认。
    now[0] = stamp(DAYS[2], 9, 23, 0)
    assert cli.main(["push", "--harness"]) == 1
    error = capsys.readouterr()
    assert not error.out and "09:23" in error.err and len(wb.writes) == 8
    assert (
        journal.dispatch(live, DAYS[2], journal.read(live, "morning", DAYS[2])) == proof
    )
