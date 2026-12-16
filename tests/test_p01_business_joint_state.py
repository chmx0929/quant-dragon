"""双模板混合、交易状态与公告备份的独立断言。"""

import numpy as np
import pandas as pd

from research.p01.business_grid.discovery import joint_kernel as jk, notice_gaps as ng


def test_decomposition_orders_distinct_shapes_and_preserves_row_ties():
    rng = np.random.default_rng(7516)
    n = 36
    templates = np.tile([0, 1], n // 2)
    shapes = np.arange(n) // 4
    q = rng.integers(-2, 4, size=(4, 3, 11, n)).astype(float)
    q[:, :, 0] = -1.0e8
    q[:, :, 2, :5] = 10.0
    q[:, :, 4, :] = -1.0e8
    q[:, :, 4, 1] = 0.0
    widths = np.array([(a, b) for a in range(4) for b in range(4)])
    rankings = jk.top(q, templates, shapes, 2)
    pairs = jk.combine(q, rankings, shapes, widths)
    for u, w in enumerate(widths):
        for j in range(3):
            for k in range(11):
                scores = [q[w[templates[i]], j, k, i] for i in range(n)]
                selected = []
                for i in sorted(range(n), key=lambda v: -scores[v]):
                    if scores[i] < -1e7 or any(
                        shapes[i] == shapes[p] for p in selected
                    ):
                        continue
                    selected.append(i)
                    if len(selected) == 2:
                        break
                assert pairs[u, j, k].tolist() == (selected + [-1, -1])[:2]


def test_switch_does_not_replace_already_scheduled_sells():
    n = 7
    orders = np.full((5, 2, 2), -1, np.int16)
    orders[3, 0, 0] = 1
    orders[1, 1, 1] = 0
    stocks = np.zeros((2, 2, n), np.int16)
    stocks[1, 1] = 1
    sold = np.full_like(stocks, -1)
    sold[1, 1, 0] = 3
    sold[0, 0, 1] = 3
    sold[0, 0, 3] = 5
    op = np.full((n, 2), 10.0)
    op[3, 1] = 12
    op[5, 0] = 9
    mark = np.full((n, 2), 10.0)
    mark[1, 1] = 8
    mark[2, 1] = 11
    grades = np.ones((2, 2, n), bool)
    dates = np.array([0, 1, 1, 1, 1, 1, 1])
    hot = bull = np.ones(n, bool)
    # 买入日市场变差仍按原计划，已经卖出的当晚才可重新发出下一笔。
    market = np.array([True, False, True, True, True, True, True])
    args = (
        orders,
        np.array([0, 1]),
        np.array([0, 1]),
        stocks,
        sold,
        op,
        mark,
        dates,
        hot,
        bull,
        market,
        grades,
        np.array([[0, 1], [0, 1]], bool),
        0,
        0,
    )
    actual = jk.step(*args)
    np.testing.assert_allclose(actual, (2, 1, 0.99, 0.10), atol=1e-12)
    grades[0, 0, 3] = False
    np.testing.assert_allclose(jk.step(*args), (1, 1, 1.1, 0.1))
    market[0] = False
    np.testing.assert_allclose(jk.step(*args), (0, 0, 1.0, 0.0))


def test_individual_channel_masks():
    assert jk.channel(0, False, True, True) == 3
    assert jk.channel(0, False, True, False) == 4
    assert jk.channel(1, False, False, True) == -1
    assert jk.channel(4, True, True, False) == 0
    assert jk.channel(1, True, False, True) == 2
    assert jk.channel(5, False, True, True) == 1


def test_same_day_alternative_is_not_proof_of_original_file_contents():
    x = dict(
        ts_code="a",
        ann_date="20260501",
        title="上市流通提示",
        rec_time="2026-05-01 00:00:00",
        method="文字",
        trusted="True",
        sha="x",
        text_sha="text",
        url="u",
        path="s",
    )
    data = [
        dict(x, key="missing", method="无正文", trusted="False", sha="", text_sha=""),
        dict(x, key="true", rec_time="2026-05-01 18:00:00"),
        dict(x, key="otherday", ann_date="20260502"),
        dict(x, key="otherstock", ts_code="b"),
        dict(x, key="untrusted", trusted="False"),
    ]
    a = ng.links(pd.DataFrame(data))
    assert (
        len(a) == 1
        and a.key_readable.iloc[0] == "true"
        and a.covered.all()
        and not a.same_time.any()
    )
    b = ng.links(pd.DataFrame(data[0:1] + data[2:]))
    assert len(b) == 1 and not b.covered.any()
