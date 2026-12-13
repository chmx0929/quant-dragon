"""不依赖本机行情的核心角色研究边界用例。"""

from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

from research.subjective.corelab import (
    account,
    common,
    sectors,
    verify,
)


def panel():
    days = np.array(pd.bdate_range("2023-10-02", "2024-04-05").strftime("%Y%m%d"))
    n, m = len(days), 8
    start = int(np.searchsorted(days, "20240102"))
    arr = np.full((n, m), 10.0)
    ok = np.ones_like(arr, bool)
    p = NS(
        days=days,
        years=days.astype(int) // 10000,
        weekday=pd.to_datetime(days).weekday.to_numpy() + 1,
        adj=arr.copy(),
        close=arr.copy(),
        mark=arr.copy(),
        open=arr.copy(),
        aopen=arr.copy(),
        valid=ok.copy(),
        buy=ok.copy(),
        sell=ok.copy(),
        ceiling=arr + 1,
        floor=arr - 1,
        pre_close=arr.copy(),
        ma5=arr.copy(),
        factor=arr / 10,
        delisted=~ok,
        halted=~ok,
        gates=np.ones((4, n), bool),
        suitable=ok.copy(),
        codes=np.array([f"{k:06d}.SZ" for k in range(m)]),
    )
    return p, start


def simulate(
    p,
    d,
    entries,
    mode=0,
    slots=1,
    cool=0,
    limit=0,
    industry=None,
    length=14,
    wave=None,
    weekday=0,
):
    p.adj = p.close * p.factor
    p.mark = pd.DataFrame(p.adj).ffill().to_numpy()
    p.aopen = p.open * p.factor
    rows = np.array(
        [(d + t, j, g, 0, 0, 1, 0, 0) for t, j, g in entries], np.int32
    ).reshape(-1, 8)
    ptr = np.r_[0, np.cumsum(np.bincount(rows[:, 0], minlength=len(p.days)))].astype(
        np.int32
    )[None, :]
    rank = np.arange(len(rows), dtype=np.int32)[None, :]
    index = industry if industry is not None else np.ones((len(p.days), 3))
    rule = dict.fromkeys(common.RULE, 0)
    rule.update(exit=mode, slots=slots, cool=cool, limit=limit, day=weekday)
    return verify.one(
        rule,
        p,
        account.bars(p),
        (rows, None, index, None),
        (str(p.days[d]), str(p.days[d + length - 1])),
        book=(rows, ptr, rank),
        wave=wave,
    )


def test_roles_independent_and_overlap():
    price = np.array(
        [
            [10.0] * 6,
            [11.0, 10.1, 10, 10, 10, 10],
            [12, 10.1, 10, 10, 10, 10],
            [14.0, 11, 10, 10, 10, 10],
        ]
    )
    amount = np.ones_like(price)
    amount[:, 0] = 100
    role = sectors.assign_roles(
        price, amount, np.array([100, 102, 104, 106]), np.arange(6)
    )
    assert role == {0: 7, 1: 8}
    assert (
        sectors.assign_roles(
            price[:, :5], amount[:, :5], np.array([100, 102, 104, 106]), np.arange(5)
        )
        == {}
    )


def test_timing_close_must_be_observed_first():
    ix = np.array([1, 1.02, 1.03, 1.13, 1.18, 1.16, 1.10, 1.17])
    m = np.ones_like(ix)
    assert (0, 0, 3, 3) in list(sectors.episodes(ix, m))
    assert (3, 0, 4, 6) in list(sectors.episodes(ix, m))
    for t in range(1, len(ix)):
        assert list(sectors.episodes(ix[:t], m[:t])) == [
            x for x in sectors.episodes(ix, m) if x[3] < t
        ]
    ix[2] = np.nan
    assert (0, 0, 3, 3) not in list(sectors.episodes(ix, m))


def test_no_reviving_past_membership_and_no_retroactive_role():
    p, _ = panel()
    p.adj[1:5, 0] = [10, 11, 12, 13]
    p.amount = np.ones_like(p.adj)
    p.market = np.ones(len(p.days))
    p.suitable[7, 0] = False
    g = NS(start=1, cols=np.arange(8), mask=np.ones((len(p.days) - 1, 8), bool))
    data = np.ones(len(p.days) - 1)
    data[1:3] = [1.01, 1.02]
    data[3:] = 1.06
    stats = [dict(episodes=0, claims=0, too_few=0, multi=0) for _ in range(4)]
    out = []
    parts = sectors.group_rows(p, g, data, 0, out, stats)
    rows = np.concatenate(parts)
    assert rows[rows[:, 1] == 0, 0].tolist() == [4, 5, 6]


def test_hold_ten_is_buy_day_zero_and_no_pre_spending():
    p, d = panel()
    res, trace, tr = simulate(p, d, [(i, 0, 0) for i in range(13)], mode=3)
    assert res["closed"] == 1 and res["open"] == 1
    assert tr[0]["entry"] == d + 1 and tr[0]["exit"] == d + 11
    assert tr[1]["entry"] == d + 12
    assert trace[10, 3] == 0 and trace[11, 3] == 1
    assert tr[0]["quantity"] == pytest.approx(1 / 11)


def test_no_fill_on_limit_and_no_replacement():
    p, d = panel()
    p.open[d + 1, 0] = 11.0
    p.buy[d + 1, 0] = False
    s, _, tr = simulate(p, d, [(0, 0, 0), (0, 1, 1), (1, 0, 0)])
    assert s["blocked_buys"] == 1 and len(tr) == 1 and tr[0]["entry"] == d + 2


def test_one_per_group_and_one_per_ticker():
    p, d = panel()
    _, _, tr = simulate(p, d, [(0, 0, 0), (0, 0, 1), (0, 1, 0), (0, 2, 1)], slots=3)
    assert [h["stock"] for h in tr] == [0, 2]


@pytest.mark.parametrize("px,filled", [(10.0, False), (9.99, True), (10.1, False)])
def test_price_cap_planned_before_open(px, filled):
    p, d = panel()
    p.open[d + 1, 0] = px
    _, _, tr = simulate(p, d, [(0, 0, 0)], limit=2)
    assert bool(tr) == filled
    if filled:
        assert tr[0]["quantity"] == pytest.approx(0.1)


def test_split_stock_and_suspension_keeps_mark_then_sell():
    p, d = panel()
    p.factor[d + 2 :, 0] = 2.0
    p.close[d + 2 :, 0] = p.open[d + 2 :, 0] = 5.0
    p.pre_close[d + 2 :, 0] = 5.0
    p.floor[d + 2 :, 0] = 4.5
    p.ceiling[d + 2 :, 0] = 5.5
    p.sell[d + 2, 0] = False
    p.halted[d + 2, 0] = True
    p.open[d + 2, 0] = p.close[d + 2, 0] = np.nan
    res, trace, tr = simulate(p, d, [(0, 0, 0)])
    assert res["blocked_sells"] == 1 and tr[0]["exit"] == d + 3
    np.testing.assert_allclose(trace[:, 0], 1)
    assert tr[0]["exit_signal"] == d + 1


def test_pending_orders_delisting_zero_and_mark():
    p, d = panel()
    p.sell[d + 2 :, 0] = False
    p.open[d + 2 :, 0] = 9.0
    p.valid[d + 2 :, 0] = False
    p.delisted[d + 4 :, 0] = True
    s, path, tr = simulate(p, d, [(0, 0, 0), (3, 1, 1), (4, 1, 1)], mode=0, length=6)
    assert tr[0]["ret"] == -100 and tr[0]["reason"] == "writeoff"
    assert s["writeoffs"] == 1 and tr[1]["reason"] == "mark"
    assert path[-1, 0] == pytest.approx(1 / 11)
    assert s["open"] == 1 and s["closed"] == 1


def test_ma_equality_under_floating_noise():
    p, d = panel()
    p.ma5[d + 1, 0] = 10.000000000000002
    assert (
        account._exit(6, 0, True, 7.648512, 7.648512000000001, 8.0, 9.0, 1.0, 1.0, True)
        == 0
    )
    res, _, _ = simulate(p, d, [(0, 0, 0)], mode=6)
    assert res["closed"] == 0


def test_sector_signal_sell_at_next_open_and_do_not_bridge_gaps():
    p, d = panel()
    s = np.ones((len(p.days), 3))
    s[d + 2 :, 0] = 1.10
    p.open[d + 3, 0] = 9.5
    _, _, tr = simulate(p, d, [(0, 0, 0)], mode=15, industry=s)
    assert tr[0]["exit"] == d + 3
    assert tr[0]["ret"] == pytest.approx(-5)
    s[d + 1, 0] = np.nan
    assert simulate(p, d, [(0, 0, 0)], mode=15, industry=s)[0]["closed"] == 0


@pytest.mark.parametrize("cool,num", [(0, 2), (1, 1), (2, 1)])
def test_buy_again(cool, num):
    p, d = panel()
    s, _, _ = simulate(p, d, [(0, 0, 0), (3, 0, 0)], cool=cool)
    assert s["closed"] == num


def test_wave_confirmation_after_buy_and_expiry_precedence():
    p, d = panel()
    wave = np.zeros((len(p.days), 3), bool)
    wave[d, 0] = True
    wave[d + 2, 1] = True
    wave[d + 4, 0] = True
    _, _, tr = simulate(p, d, [(0, 0, 0)], mode=3, wave=wave)
    assert (tr[0]["exit_signal"], tr[0]["exit"], tr[0]["reason"]) == (
        d + 4,
        d + 5,
        "wave",
    )
    wave[d + 4, 0] = False
    wave[d + 10, 0] = True
    _, _, tr = simulate(p, d, [(0, 0, 0)], mode=3, wave=wave)
    assert (tr[0]["exit"], tr[0]["reason"]) == (d + 11, "expiry")
    wave[d + 10, 0] = False
    row, _, tr = simulate(p, d, [(0, 0, 0)], mode=17, wave=wave)
    assert row["open"] == 1 and tr[0]["reason"] == "mark" and pd.isna(row["win"])


def test_weekday_only_limits_orders_not_exit():
    p, d = panel()
    friday = next(i for i in range(d, len(p.days)) if p.weekday[i] == 5)
    _, _, tr = simulate(
        p, friday - 1, [(0, 0, 0), (1, 1, 1), (2, 2, 2)], mode=0, weekday=5
    )
    assert len(tr) == 1 and tr[0]["stock"] == 1
    assert p.weekday[tr[0]["entry"]] == 1 and p.weekday[tr[0]["exit"]] == 2
    assert tr[0]["age"] == 1
    # 模拟周五休市，当周无周五信号，不能使用周四记录。
    p.weekday[friday] = 1
    _, _, tr = simulate(p, friday - 1, [(0, 0, 0), (1, 1, 1)], mode=0, weekday=5)
    assert not tr


def test_cooldown_in_market_days_and_eligibility_emergency():
    p, d = panel()
    _, _, tr = simulate(p, d, [(0, 0, 0), (21, 0, 0), (22, 0, 0)], cool=1, length=26)
    assert [h["signal"] - d for h in tr] == [0, 22]
    p.valid[d + 3 :, 0] = False
    _, _, tr = simulate(p, d, [(0, 0, 0)], mode=17)
    assert tr[0]["reason"] == "eligibility" and tr[0]["exit"] == d + 4


def test_reserve_fractional_and_partial_cash():
    p, d = panel()
    p.open[d + 1, 0] = 9.5
    _, trace, tr = simulate(p, d, [(0, 0, 0)], mode=0, slots=3, limit=2)
    assert tr[0]["spent"] == pytest.approx(0.95 / 3)
    assert trace[1, 1] == pytest.approx(1 - 0.95 / 3)
    assert trace[2, 0] == pytest.approx(1 + 0.05 / 3)


def test_sector_minimum_and_no_bridge_when_quotes_drop():
    mask = np.ones((4, 10), bool)
    prior = mask.copy()
    prior[3, 5:] = False
    quotes = mask.copy()
    quotes[0, 8:] = False
    quotes[1, 7:] = False
    ret = np.full((4, 10), 0.05)
    ret[~quotes] = 0
    path, count = sectors.sector_curve(ret, prior, quotes, mask)
    np.testing.assert_allclose(path, [1.04, np.nan, 1.05, np.nan], equal_nan=True)
    np.testing.assert_array_equal(count, [10, 10, 10, 5])


def test_delaying_membership_preserves_dates():
    from research.subjective.corelab.members import Group

    g = Group("group", "test", 3, np.array([0]), np.arange(8)[:, None])
    assert sectors.delayed(g, 0) is g
    later = sectors.delayed(g, 2)
    assert later.start == 5 and later.mask[:, 0].tolist() == list(range(6))
    with pytest.raises(ValueError):
        sectors.delayed(g, -1)


def test_signal_day_cutoff_and_timezone():
    from research.subjective.corelab.members import signal_day

    for stamp, day in (
        ("2026-11-05T20:45:00", "20261105"),
        ("2026-11-05T12:45:01+00:00", "20261106"),
        ("2026-11-05T20:45:01+08:00", "20261106"),
    ):
        assert signal_day(stamp, "20:45:00") == day


def test_high_excludes_current_bar_and_amount_uses_previous_twenty(
    tmp_path, monkeypatch
):
    import pickle

    from research.subjective.corelab import features

    days = pd.bdate_range("2021-01-04", periods=300).strftime("%Y%m%d").to_numpy(str)
    n = len(days)
    arr = np.full((n, 2), 10.0)
    d = 260
    high = arr.copy()
    high[d] = 30.0
    high[d - 5, 1] = 20.0
    amount = arr.copy()
    amount[d, 0] = 6.99
    amount[d, 1] = 7
    p = NS(
        days=days,
        listed=np.array([0, 0]),
        open=arr.copy(),
        high=high,
        low=arr.copy(),
        factor=np.ones_like(arr),
        pre_close=arr.copy(),
        close=arr.copy(),
        adj=arr.copy(),
        valid=np.ones_like(arr, dtype=bool),
        amount=amount,
    )
    (tmp_path / "index").mkdir()
    (tmp_path / "index/sse_daily.pkl").write_bytes(
        pickle.dumps({v: dict(close=100) for v in days})
    )
    monkeypatch.setattr(features, "DATA", tmp_path)
    features.prepare(p)
    assert not (p.flags[d, 0] & (1 << 10)) and p.flags[d, 1] & (1 << 10)
    assert p.flags[d + 1, 0] & (1 << 11)
    assert p.flags[d, 0] & (1 << 12) and not (p.flags[d, 1] & (1 << 12))
    assert p.gates[1, d] and p.scores[3, d, 0] == 0


def test_every_dimension_and_membership_bit():
    from research.subjective.corelab import features, grid

    p, d = panel()
    p.flags = np.ones_like(p.valid, np.uint16)
    p.r5 = np.zeros_like(p.adj)
    p.scores = np.zeros((6, *p.r5.shape))
    rec = np.array(
        [
            (d, 1, 0, 0, 61, 5, 1, 2),
            (d, 0, 0, 0, 61, 5, 0, 3),
            (d, 3, 1, 0, 60, 4, 1, 4),
            (d, 4, 0, 0, 250, 4, 0, 5),
        ],
        np.int32,
    )
    sec = np.ones((len(p.days), 2))
    rule = dict(event=0, role=3, age=3, entry=0, rank=3)
    book = grid.compact(p, rec, sec, rule)[0]
    assert book[:, 1].tolist() == [0, 1, 4]
    for k, expected in [(7, [0, 1]), (8, [1]), (1, [0, 1]), (2, []), (6, [0, 1, 4])]:
        assert (
            grid.compact(p, rec, sec, dict(rule, role=k))[0][:, 1].tolist() == expected
        )
    table, ptr, ranks = features.books(p, rec, sec, 0)
    key = (rule["role"] * len(common.AGE) + rule["age"]) * len(common.ENTRY)
    np.testing.assert_array_equal(table[ranks[3, ptr[key, d] : ptr[key, d + 1]]], book)


def test_late_signals_do_not_change_earlier_trades():
    p, d = panel()
    schedule = [(i, i % 4, i % 3) for i in range(12)]
    _, first, _ = simulate(p, d, schedule, mode=1, slots=3)
    p.close[d + 6 :] *= 0.7
    p.open[d + 6 :] = 9.25
    _, other, _ = simulate(p, d, schedule, mode=1, slots=3)
    np.testing.assert_array_equal(first[:6], other[:6])


def test_refuse_sealed_year_and_invalid_query():
    from research.subjective.corelab.query import filters

    with pytest.raises(ValueError):
        common.load_panel("20270101")
    with pytest.raises(ValueError):
        common.period(np.array([], str), "20260101", "20270101")
    assert filters(["role=弹性", "slots=10", "timeout=0"], wave=True) == [
        ("role", "=", 3),
        ("slots", "=", 10),
        ("wave_timeout", "=", 0),
    ]
    for invalid in [["role=9"], ["age=0", "age=1"], ["slots=2"], ["timeout=20"]]:
        with pytest.raises(ValueError):
            filters(invalid)
    with pytest.raises(ValueError):
        filters(["exit=3"], wave=True)


def test_new_grid_excludes_base_duplicates():
    from research.subjective.corelab.waves import new_params

    basic = np.array(
        [
            [1, 2, 3, 4, 1, 0, 0, 0, 3, 0],
            [1, 2, 3, 4, 1, 0, 0, 0, 3, 1],
            [1, 2, 3, 4, 1, 0, 0, 0, 5, 0],
            [1, 2, 3, 4, 1, 1, 0, 0, 3, 0],
        ],
        np.int32,
    )
    out = new_params("refine", basic)
    assert len(out) == 12 and set(out[:, -1]) == {3, 4, 5, 11, 12, 17}
    assert not ((out[:, 5] == 0) & (out[:, 8] == 3)).any()


def test_review_gate_rejects_one_bad_dimension_and_no_trades():
    from research.subjective.corelab.evaluate import passes
    from research.subjective.corelab.selection import score

    sw = dict(total=1, closed=20, entry_days=12, win=55, dd=25, ex_best=0.01)
    assert all(passes(True, sw, dict(total=0.5)).values())
    for key, value in [
        ("win", 54.99),
        ("dd", 25.01),
        ("ex_best", 0),
        ("total", 0),
        ("entry_days", 11),
        ("closed", 19),
    ]:
        assert not all(passes(True, {**sw, key: value}, dict(total=0.5)).values())
    assert not all(passes(True, sw, dict(total=0)).values())
    frame = pd.DataFrame(
        [
            {
                **sw,
                "closed": 0,
                "wins": 0,
                "cagr": 0,
                "worst_year": 0,
                "positive_years": 0,
            }
        ]
    )
    raw, passed, count = score(frame, True)
    assert raw[0] == -100 and passed[0] < count


def test_manifest_identifies_missing_and_changed_files():
    from research.subjective.corelab.integrity import changes

    src = dict(protocol="a", files={"a": "1", "b": "2"}, source={})
    alt = dict(protocol="a", files={"a": "3"}, source={"f": "a"})
    assert changes(src, src) == []
    assert changes(src, alt) == ["source/f", "files/a", "files/b"]


def test_pooled_query_does_not_mix_wave_and_fixed_exits():
    from research.subjective.corelab.query import filters, pooled_rows

    df = pd.DataFrame(
        dict(
            wave=[0, 1, 1], exit=[3, 3, 17], min_total=[1, -2, 1], min_win=[50, 68, 55]
        )
    )
    assert pooled_rows(df, filters(["exit=3"]), None).index.tolist() == [0]
    assert pooled_rows(df, filters(["timeout=10"], wave=True), None).index.tolist() == [
        1
    ]
    assert pooled_rows(df, filters(["timeout=0"], wave=True), None).index.tolist() == [
        2
    ]
    assert pooled_rows(df, [], 50).index.tolist() == [0, 2]
    assert pooled_rows(df, [], 55).index.tolist() == [2]


def test_event_stress_spacing_includes_events_without_claims():
    from research.subjective.corelab.pool_stress import choose

    seq = [
        (4, 0, 0.05, 0.02, []),
        (5, 0, 0.13, 0.06, [(5, 0, 1, 1)]),
        (6, 1, 0.04, 0.03, []),
        (9, 0, 0.06, 0.02, [(9, 0, 0, 5)]),
    ]
    wave, claims = choose(seq, (12, 2), 5, 2, 5)
    assert np.where(wave[:, 0])[0].tolist() == [4, 9]
    assert not wave[:, 1].any()
    assert claims.tolist() == [[9, 0, 0, 5]]


def test_five_signals_in_same_market_batch_do_not_create_independent_history():
    from research.subjective.corelab.robust import resample

    grouped = [dict(reason="expiry", entry=5, ret=2)] * 3 + [
        dict(reason="expiry", entry=7, ret=-1)
    ] * 2
    marks = grouped + [dict(reason="mark", entry=10, ret=2)]
    ticks = np.ones((25, 1))
    report = resample(ticks, marks, n=100)
    assert (
        report["days"] == 2
        and report["return_lower"] == 0
        and report["return_upper"] == 0
    )
    assert report["win_lower"] == 0 and report["win_upper"] == 100


def test_joint_reconciles_both_anchors(tmp_path, monkeypatch):
    from research.subjective.corelab import joint

    monkeypatch.setattr(joint, "OUT", tmp_path)
    row = dict(zip(joint.KEYS, [3, 5, 2, 5, 20, 20, 0.7, 0.03, 20, 10200], strict=True))
    results = dict(total=10, dd=3, closed=4, wins=3, open=0)
    frame = pd.DataFrame(
        [
            dict(source="sw", strategy="friday", period=w, **row, **results)
            for w in ("long", "review")
        ]
    )
    for file in ("event_variants", "weekly"):
        frame.to_csv(tmp_path / (file + ".csv"), index=False)
    joint_row = dict(row, day=5)
    joint_row.update(
        {w + "_" + k: v for w in ("long", "review") for k, v in results.items()}
    )
    joint.reconcile(pd.DataFrame([joint_row]), "sw")
    with pytest.raises(AssertionError):
        joint.reconcile(pd.DataFrame([dict(joint_row, long_total=11)]), "sw")


def test_git_protocol_eol_recognizes_content_changes(tmp_path):
    from hashlib import sha256

    src = tmp_path / "protocol.md"
    original = b"entry\r\nexit\r\n"
    src.write_bytes(original)
    first = common.text_digest(src, crlf=True)
    assert first == sha256(original).hexdigest()
    src.write_bytes(b"entry\nexit\n")
    assert common.text_digest(src, crlf=True) == first
    src.write_bytes(b"exit\nentry\n")
    assert common.text_digest(src, crlf=True) != first
