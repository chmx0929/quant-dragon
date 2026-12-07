import math

import numpy as np

from research.rebuild.factorial_detail import check_scores, daily_account, segments


def test_half_position_retains_cash_on_missing_mark_at_year_end_and_rotates():
    days = ["20241230", "20241231", "20251231", "20261204"]
    marks = {"X": [120., np.nan, 200., 90.], "Y": [30., 30., 30., 60.]}
    closed = [dict(c="X", d=days[0], entry_px=100., x=days[2], exit_px=150., weight=.5)]
    open_end = [dict(c="Y", d=days[2], entry_px=25., weight=.5)]
    # Both sides charge cost on the allocated capital. Idle cash earns zero.
    fee, side = .4, math.sqrt(.996)
    first_close = .5 + .5 * 120 / 100 * side
    proceeds = .5 + .5 * 150 / 100 * side**2
    expected = np.array([first_close, first_close, proceeds * (.5 + .5 * 30 / 25 * side),
                         proceeds * (.5 + .5 * 60 / 25 * side)])
    nav, wins, count = daily_account(days, marks, closed, open_end, fee)
    np.testing.assert_allclose(nav, expected)
    cuts = [1, 2, 3]
    check_scores(dict(log_nav=np.log(expected[cuts]), n=[0, 1, 0], wins=[0, 1, 0]),
                 nav, wins, count, cuts)
    results = segments(days, nav, wins, count, cuts)
    assert results["2025"]["win"] == 100.
    assert results["2026"]["win"] is None
    assert results["2026"]["net"] == round(100*(expected[-1]/expected[-2]-1), 5)
