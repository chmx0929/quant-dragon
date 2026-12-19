"""覆盖真实交接、分层边界和连续持仓。交易及故障注入仅针对临时目录。"""

from dataclasses import replace
import json
from shutil import copyfile, copytree

import numpy as np
import pytest

from config import a21337 as cfg
from online.a21337 import (
    archive,
    funnel,
    model,
    portfolio as pf,
    provider as src,
    report,
    service,
    sizing,
)
from tests.test_a21337_safeguards import history
from tests.test_a21337_v4 import BRIDGE, CODE, DAY, panel


def decide(p, *, blocked=(), conflicts=()):
    data = model.decide(
        p, blocked, pf.empty(), conflicts=conflicts, history=sizing.empty()
    )
    data.update(date=p.day, signal_day=p.day)
    return data


@pytest.mark.parametrize("dtype", [np.float32, np.float64])
@pytest.mark.parametrize(
    "leader, column, threshold, inclusive",
    [
        (True, 7, 0.7, True),
        (True, 6, 0.65, False),
        (False, 9, 1.10, False),
        (False, 6, 0.65, False),
        (True, 12, 5.0, True),
    ],
)
def test_boundary_in_feature_precision(dtype, leader, column, threshold, inclusive):
    p = panel(leader=leader)
    f = p.features.astype(dtype)
    p = replace(p, features=f, valid=np.array([True, False, False, False]))
    x = dtype(threshold)
    for value, expected in (
        (np.nextafter(x, dtype(-np.inf)), False),
        (x, inclusive),
        (np.nextafter(x, dtype(np.inf)), True),
    ):
        f[0, column] = value
        data = decide(p)
        assert data["has_buy"] is expected
        assert funnel.validate(data)["final"] == int(expected)
        assert report.funnel_rows(data)[-1][3] == str(int(expected))


@pytest.mark.parametrize(
    "mode,last,stock_count,ranking,momentum,final",
    [
        ("empty", None, 0, 0, 0, 0),
        ("illiquid", "allowed", 4, 0, 0, 0),
        ("blocked", "base", 4, 0, 0, 0),
        ("nogroup", "liquid", 4, 0, 0, 0),
        ("shape", "group", 4, 0, 0, 0),
        ("gate", "technical", 4, 0, 0, 0),
        ("veto", "ranking", 1, 1, 0, 0),
        ("conflict", "momentum", 1, 1, 1, 0),
        ("breakout", "final", 1, 1, 1, 1),
        ("tie", "final", 1, 1, 1, 1),
        ("risk", "final", 1, 1, 1, 1),
    ],
)
def test_all_stop_points_match_display(
    mode, last, stock_count, ranking, momentum, final
):
    ma = {"veto": 4.99, "breakout": 2.0}.get(mode, 5.0)
    p = panel(ma, leader=mode != "breakout")
    if mode == "empty":
        p.valid[:] = False
    elif mode == "illiquid":
        p.features[:, 7] = 0.1
    elif mode == "nogroup":
        p.features[:, 28] = 0
    elif mode == "shape":
        p.features[:, 0] = 2
    elif mode == "gate":
        p.market["sentiment"] = cfg.SENTIMENT_MIN - 1
    blocked = p.codes if mode == "blocked" else [CODE] if mode == "risk" else []
    data = decide(p, blocked=blocked, conflicts=(CODE,) if mode == "conflict" else ())
    rows = report.funnel_rows(data)
    assert len(rows) == 10 and all(len(r) == 7 and r[0] == DAY for r in rows)
    counts = funnel.validate(data)
    assert list(counts.values())[-3:] == [ranking, momentum, final]
    assert data["funnel_last"] == last
    assert len(data["funnel_stocks"]) == stock_count
    assert [r[1] for r in rows if r[5] != "—"] == (
        [funnel.LABELS[last]] if last else []
    )
    if last:
        row = next(r for r in rows if r[5] != "—")
        assert row[5].split("、") == data["funnel_stocks"]
    assert [int(r[3]) for r in rows[1:]] == list(counts.values())
    assert [int(r[4]) for r in rows[2:]] == [
        int(x[3]) - int(y[3]) for x, y in zip(rows[1:], rows[2:])
    ]
    assert len(data["orders"]) == final
    if ranking:
        assert data["top_code"] == ("600002.SH" if mode == "risk" else CODE)
        if final:
            assert data["orders"][0]["code"] == data["top_code"]
        if mode == "breakout":
            assert data["momentum_pass"] is None and "不适用" in rows[-2][-1]
        else:
            assert data["momentum_pass"] is bool(momentum)
    else:
        assert data["first_ma5"] is data["momentum_pass"] is data["top_score"] is None
        assert data["top_code"] == "" and "未复核" in rows[-2][-1]
        assert "首名相对前五日" not in report.selection(data)


@pytest.mark.parametrize(
    "field,value",
    [
        ("funnel_momentum", 0),
        ("funnel_ranking", 2),
        ("momentum_pass", False),
        ("funnel_last", "technical"),
        ("funnel_stocks", ["600002.SH 乙"]),
        ("top_code", "600002.SH"),
        ("market_gate", False),
        ("signal_day", "20261218"),
    ],
)
def test_funnel_does_not_publish_inconsistent_plan(field, value):
    with pytest.raises(src.InputError):
        report.funnel_rows(dict(decide(panel()), **{field: value}))


@pytest.mark.parametrize(
    "span,expected",
    [
        ("9:30-10:30", True),
        ("09:30-10:30", True),
        ("9:30:01-10:30", False),
        ("9:00-9:30", False),
        (" 9:00 - 9:10， 9:20-10:30:00 ", True),
        ("", True),
    ],
)
def test_halt_uses_actual_time(span, expected):
    assert src.halted_at([span], "09:30:00") is expected


@pytest.mark.parametrize("span", ["9:75-10:30", "9:30", "12:00-9:31", "09:30-09:30"])
def test_malformed_interval_stops_check(span):
    with pytest.raises(src.InputError):
        src.halted_at([span], "09:30")


def test_historical_out_of_place_morning_and_v3_ledger_rejected(tmp_path):
    for i, (source, target) in enumerate(
        [
            ("limit_v3/morning_20261217.json", "limit_v4/morning_20261217.json"),
            ("limit_v3/plan_20261217.json", "limit_v3/plan_20261218.json"),
        ]
    ):
        live = copytree(BRIDGE, tmp_path / str(i))
        copyfile(live / source, live / target)
        with pytest.raises(src.InputError):
            archive.inspect_chain(live)


def test_v3_morning_cannot_be_resent(tmp_path):
    with pytest.raises(src.InputError, match="历史版本"):
        service.sync(
            "morning",
            cfg.FIRST_RUN,
            lambda *_: pytest.fail("禁止同步"),
            live=BRIDGE,
            cache=tmp_path,
        )


def test_sidecar_locked_even_if_count_unchanged(tmp_path):
    path = src.CACHE / "snapshot" / cfg.FIRST_RUN / "funnel_v4.json"
    if not path.is_file():
        pytest.skip("本机无封存漏斗旁证")
    sidecar = tmp_path / "snapshot" / cfg.FIRST_RUN / path.name
    sidecar.parent.mkdir(parents=True)
    copyfile(path, sidecar)
    last, stocks = funnel.first_run_stocks(tmp_path)
    assert last == "technical" and len(stocks) == 15
    data = json.loads(sidecar.read_bytes())
    data["stocks"][0] = "600001.SH 错误"
    sidecar.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(src.InputError, match="旁证"):
        funnel.first_run_stocks(tmp_path)


@pytest.mark.parametrize(
    "field,value",
    [("failed_exits", 0), ("trigger", "20261222"), ("days", 3), ("reserved", 0.75)],
)
def test_chain_detects_position_drift_after_rehash(tmp_path, monkeypatch, field, value):
    days, invoke, live = history(tmp_path, monkeypatch)
    for day in days[1:4]:
        invoke("morning", day)
        close = invoke("plan", day)
    assert archive.inspect_chain(live)["last_plan"] == days[3]
    position = close["account"]["positions"][0]
    assert position[field] != value
    position[field] = value
    close.pop("sha256")
    close["sha256"] = archive.hash_record(close)
    archive.address(live, "plan", days[3]).write_text(
        json.dumps(close), encoding="utf8"
    )
    with pytest.raises(src.InputError):
        archive.inspect_chain(live)
    with pytest.raises(src.InputError):
        invoke("morning", days[4])
    assert not archive.address(live, "morning", days[4]).exists()


@pytest.mark.parametrize(
    "day,qty",
    [
        (cfg.FIRST_RUN, (3049, 2479, 1279, 209, 15)),
        (cfg.EFFECTIVE, (3050, 2479, 1365, 119, 5)),
    ],
)
def test_pinned_handoff_reconstructed_from_local_snapshot(day, qty):
    """从日线和原风险数据逐只过滤，不拿展示表中的数量作输入。"""
    from online.a21337 import snapshot, risk

    if not (
        archive.address(src.LIVE, "plan", day).is_file()
        and (src.CACHE / "snapshot" / day / "manifest.json").is_file()
    ):
        pytest.skip("未用真实交接原件部署")
    original = archive.read(src.LIVE, "plan", day)
    cal, inputs = snapshot.reopen(src.CACHE, day)
    p = model.build(
        cal, inputs.prices, inputs.master, inputs.limits, anchors=inputs.earlier
    )
    blocked = risk.screen(inputs.feed)["blocked"]
    v = p.features
    x = inputs.prices[day].reindex(p.codes)
    active = np.flatnonzero(p.valid).tolist()
    allowed = [i for i in active if p.codes[i] not in blocked]
    liquid = [
        i
        for i in allowed
        if x.amount.iloc[i] >= 70000
        and x.close.iloc[i] > 2
        and abs(x.pct_chg.iloc[i]) < 9.8
        and all(np.isfinite(v[i, [2, 4, 5, 9]]))
    ]
    group = [
        i
        for i in liquid
        if v[i, 28] > 0 and v[i, 33] >= 0.5 and v[i, 25] >= 0.5 and v[i, 29] > 0
    ]
    tech = [
        i
        for i in group
        if v[i, 0] > 3
        and v[i, 6] > 0.65
        and v[i, 19] < 12
        and v[i, 5] > 1
        and v[i, 12] > 0
    ]
    assert tuple(map(len, (active, allowed, liquid, group, tech))) == qty
    stocks = [f"{p.codes[i]} {p.names[i]}" for i in tech]
    data = decide(p, blocked=blocked)
    assert data["funnel_stocks"] == stocks and not data["top_code"]
    assert list(funnel.validate(original).values()) == [*qty, 0, 0, 0, 0]
    replay = service.replay(day)
    rows = report.funnel_rows(original)
    assert rows == report.funnel_rows(replay)
    assert rows[5][5] == "、".join(stocks)
    assert "未复核" in rows[-2][-1] and "首名相对前五日" not in report.selection(
        original
    )

    def score(k):
        line = v[k].astype(float)
        return (
            2 * line[6]
            + min(4, line[9])
            + 0.35 * line[5]
            + 2 * line[25]
            + line[33]
            + 0.2 * line[28]
        )

    # 两天市场门都关闭。只在独立内存副本中令门槛通过，比较条件池完整排序。
    winner = min(tech, key=lambda k: (-score(k), p.codes[k]))
    trial = decide(
        replace(p, market={**p.market, "sentiment": 70, "limit_up": 80}),
        blocked=blocked,
    )
    assert trial["top_code"] == p.codes[winner]
    assert trial["top_score"] == pytest.approx(score(winner), abs=1e-10)


def test_next_session_keeps_original_flat_book_without_fetching(tmp_path, monkeypatch):
    if not archive.address(src.LIVE, "plan", cfg.EFFECTIVE).is_file():
        pytest.skip("缺少首个常规 v4 收盘原件")
    cal = dict(day="20261221", previous="20261218", next="20261222")
    last = archive.previous(src.LIVE, cal)
    morning = archive.read(src.LIVE, "morning", cfg.EFFECTIVE)
    assert last["sha256"] == cfg.FIRST_REGULAR_SHA
    assert morning["previous_sha256"] == last["previous_sha256"] == cfg.FIRST_RUN_SHA
    assert last["morning_sha256"] == morning["sha256"]
    monkeypatch.setattr(src, "client", lambda: pytest.fail("禁止取数"))
    result = service.morning_check(None, cal, last, tmp_path, save=False)
    assert result["account"] == pf.empty()
    assert result["decisions"] == result["exits"] == [] and not result["approved"]
    assert not list(tmp_path.iterdir())


def test_precommit_checks_stop_wrong_fen_and_preserve_branch_on_rotation(
    tmp_path, monkeypatch
):
    days, invoke, live = history(tmp_path, monkeypatch)
    invoke("morning", days[1])
    invoke("plan", days[1])
    invoke("morning", days[2])
    settle = pf.reconcile

    def altered(*args):
        book, events = settle(*args)
        events[0]["limit"] += 0.01
        return book, events

    monkeypatch.setattr(pf, "reconcile", altered)
    with pytest.raises(src.InputError, match="限价不符"):
        invoke("plan", days[2])
    assert not archive.address(live, "plan", days[2]).exists()
    monkeypatch.setattr(pf, "reconcile", settle)
    record = invoke("plan", days[2])
    # 首日买入平台突破，次日选股分支转为领涨。日终仍然使用原四日或 3% 回撤退出。
    decision = model.decide(panel(), [], record["account"], history=record["history"])
    assert (
        decision["branch"] == "高相关领涨"
        and decision["has_sell"]
        and not decision["orders"]
    )
    assert "原持仓按平台突破" in decision["rule_text"]
    assert "满 4 日" in decision["rule_text"] and "回撤达 3%" in decision["rule_text"]
    assert "满 6 日" not in decision["rule_text"]
    assert report.execution_evidence(record).endswith("日线穿价")
    assert "待卖" in report.tomorrow(record)
    assert "日线穿价" in report.tables(record)[2][2][12]


def test_wrong_release_summary_cannot_override_pending_sale(tmp_path, monkeypatch):
    days, invoke, live = history(tmp_path, monkeypatch)
    for day in days[1:3]:
        invoke("morning", day)
        invoke("plan", day)
    morning = invoke("morning", days[3])
    assert morning["exits"][0]["submit"]
    morning["decision"] = "无候选，空仓"
    morning.pop("sha256")
    morning["sha256"] = archive.hash_record(morning)
    archive.address(live, "morning", days[3]).write_text(
        json.dumps(morning), encoding="utf8"
    )
    with pytest.raises(src.InputError, match="待卖"):
        archive.inspect_chain(live)


def test_weekend_unlock_window_matches_funnel():
    from online.a21337 import risk
    from tests.test_a21337_safeguards import feed, seed

    data = feed(
        day="20261218",
        through="20261221",
        unlocks=[
            ["000001.SZ", "20261218", "20261219"],
            ["000002.SZ", "20261218", "20270120"],
            ["000003.SZ", "20261218", "20270121"],
            ["000004.SZ", "20261218", "20261218"],
        ],
    )
    assert set(risk.screen(data, seed=seed(), reviews=[])["blocked"]) == {
        "000001.SZ",
        "000002.SZ",
    }
    text = report.funnel_rows(decide(panel()))[2][2]
    assert "次一自然日" in text and "30 个自然日" in text


@pytest.mark.parametrize(
    "key", sorted(funnel.RANK_FIELDS | funnel.STOCK_FIELDS | {"first_ma5"})
)
def test_even_null_fields_must_exist_in_new_plan(key):
    p = panel()
    p.market["sentiment"] = 0
    data = decide(p)
    del data[key]
    data["sha256"] = archive.hash_record(data)
    with pytest.raises(src.InputError, match="缺少排序"):
        report.funnel_rows(data)
