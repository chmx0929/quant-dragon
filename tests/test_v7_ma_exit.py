import numpy as np

from research.rebuild.v7_ma_exit import OfficialExit, indicators, prior_five, profiles


def test_alignment_break_requires_two_valid_days_and_handles_equality():
    close = [1, 2, 3, 3, np.nan, 1, 2, 3, 0]
    result = indicators(close, (1, 2, 3))
    assert np.flatnonzero(result['lost_bull']).tolist() == [3, 8]
    assert np.flatnonzero(result['bear']).tolist() == [8]
    assert not indicators([1, 2, 3, np.nan], (1, 2, 3))['lost_bull'][-1]


def test_prior_five_excludes_current_and_accepts_partial_quotes():
    means = prior_five(np.array([1., 2., np.nan, 4., 5., 100., 0.]))
    assert np.isnan(means[:5]).all()
    assert np.allclose(means[5:], [3, 27.75])


def test_retained_market_priority_and_sentiment_for_other_signals():
    rule = OfficialExit('off_sector_dump')
    args = (0, 'X', 'Y', [1], [1], ['sector_dump', 'stock_dump'])
    assert rule.decide(*args, market=True, hold=False) == ['market_break', 'stock_dump']
    assert rule.decide(*args, market=False, hold=True) == []
    assert rule.decide(*args, market=False, hold=False) == ['stock_dump']
    assert OfficialExit('off_market_break_sector_dump').decide(*args, market=True, hold=False) == ['stock_dump']
    assert len(profiles()) == 112
