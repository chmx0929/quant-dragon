"""Regression checks for split-period attribution and the offline order jump table."""
import numpy as np

from research.rebuild.factorial_scan import SCORE, next_orders, replay_block


def test_locked_sale_rotates_at_first_fill_and_open_lot_only_marks():
    # Order 1 fails at day zero. Lot 2 spans days 1..3, blocks lot 3, and
    # funds a same-open replacement (lot 4) which remains open at the last mark.
    schedule = np.array([[1, 2, 3, 4, 0]], dtype=np.uint16)
    next_lot = next_orders(schedule, np.array([False, False, True, True, True]))
    departures = np.array([[-1, -1, 3, 4, 5]], np.int32)
    logs = np.zeros((1, 5, 3))
    logs[0, 2] = np.log([.9, 1.2, 1.2])
    logs[0, 4] = np.log([1., .95, 1.1])
    phase = np.array([[0, 0, 1, 2, 3]], dtype=np.uint8)
    wins = np.array([[0, 0, 1, 0, 0]], dtype=np.uint8)
    result = np.zeros((1,1), dtype=SCORE)
    replay_block(next_lot, departures, logs, phase, wins, result)
    row = result[0,0]
    np.testing.assert_allclose(np.exp(row["log_nav"]), [.9, 1.14, 1.32])
    np.testing.assert_array_equal(row["n"], [0,1,0])
    np.testing.assert_array_equal(row["wins"], [0,1,0])
