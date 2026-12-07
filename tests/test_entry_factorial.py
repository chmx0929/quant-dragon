import pytest

from research.rebuild import entry_factorial as f


def test_joint_filters_run_before_ranking_and_keep_ties():
    states = {w: "bull" for w in f.entry.WINDOWS}
    empty = {w: None for w in states}
    same = dict(buy_day="20260105", rank=[2], pct=6.5, amount=125e6, mean_amount=100e6,
                tail=.75, sector_ret5=2.5, sentiment=40, limit_up=50, stock=states,
                industry=states, above28=True, market_bull=True, sector_bull=True,
                bull_count=1, turn_ratio=3.)
    rows = [
        dict(same, code="missing", rank=[3], stock=empty, sector_bull=False, bull_count=0),
        dict(same, code="tie1"),
        dict(same, code="tie2"),
        dict(same, code="border", buy_day="20260106", pct=6., amount=110e6),
    ]
    tape = dict(rows=rows, windows={k: list(v) for k, v in f.entry.WINDOWS.items()}, broad=f.entry.BROAD)
    params = dict(turn_ratio_max=3., entry_ma28=1, align_mode=1, concept_mode=1, min_sec_ret5=2.5,
                  tail30_max=.75, pct_b=6., vol_b=1.1, min_amt=125e6, sent_min=40, min_limit_up=50)
    days = ["20260102", "20260105", "20260106"]
    ids, matrix, aliases = f.build_entries(tape, {"meta": {"params": params}}, days,
                                          stock_states=["any", "nonbear_5_20_60"], industry_states=["any"])
    assert sum(map(len, aliases)) == 8 * 256 * 2
    keys = {v: k for k, v in ids.items()}
    for schedule, names in zip(matrix, aliases, strict=True):
        actual = [keys[int(i)] for i in schedule if i]
        for name in names:
            profile = f.decode_profile(name)
            filtered = [r for r in rows if f.entry.qualifies(r, params | profile["params"])
                        and f.entry.allowed(r["stock"], profile["stock"])]
            first = {}
            for r in sorted(filtered, key=lambda r: r["rank"], reverse=True):
                first.setdefault(r["buy_day"], r["code"])
            assert actual == sorted(first.items())
    baseline = next(i for i, names in enumerate(aliases) if f.CONTROL in names)
    assert matrix[baseline].tolist() == [0, ids[(days[1], "tie1")], 0]


def test_grid_cannot_extend_outside_tape():
    with pytest.raises(ValueError, match="pct_b"):
        f._settings(f.LEVELS | {"pct_b": [5.]}, {"broad": f.entry.BROAD})
