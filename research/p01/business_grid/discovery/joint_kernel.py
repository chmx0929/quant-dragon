"""将同模板历史分数分解后合并，两套规则的入场窗口可不同。"""

import numpy as np
from numba import njit, prange


@njit(cache=True)
def top(scores, templates, shapes, n_templates):
    nw, nb, nm, n = scores.shape
    select = np.full((nw, n_templates, nb, nm, 2), -1, np.int16)
    for u in range(nw):
        for kind in range(n_templates):
            for e in range(nb):
                for m in range(nm):
                    for i in range(2):
                        best = -1e6
                        for j in range(n):
                            if templates[j] != kind:
                                continue
                            if (
                                i
                                and select[u, kind, e, m, 0] >= 0
                                and shapes[select[u, kind, e, m, 0]] == shapes[j]
                            ):
                                continue
                            z = scores[u, e, m, j]
                            if z > best:
                                select[u, kind, e, m, i] = j
                                best = z
    return select


@njit(cache=True)
def combine(scores, local, shapes, widths):
    nw = len(widths)
    nb = scores.shape[1]
    nm = scores.shape[2]
    orders = np.full((nw, nb, nm, 2), -1, np.int16)
    for t in range(nw):
        for e in range(nb):
            for m in range(nm):
                for i in range(2):
                    best = -1e6
                    old = -1
                    for k in range(widths.shape[1]):
                        u = widths[t, k]
                        for a in range(2):
                            j = local[u, k, e, m, a]
                            if j < 0:
                                continue
                            first = orders[t, e, m, 0]
                            if i and first >= 0 and shapes[j] == shapes[first]:
                                continue
                            z = scores[u, e, m, j]
                            if z > best or (z == best and j < old):
                                best = z
                                old = j
                    orders[t, e, m, i] = old
    return orders


@njit(cache=True, inline="always")
def channel(label, full, hot, bull):
    # b_r1104 b_r1140 b_r23400 b_s510 s510 r23400
    if label == 4:
        return 0
    if full or label == 2 or label == 5:
        return 1 if hot else 2
    if label == 3:
        return 0
    if bull:
        return 3 if label == 0 else -1
    return 4


@njit(cache=True, parallel=True)
def accounts(
    orders,
    widths,
    templates,
    stocks,
    sales,
    opening,
    mark,
    dates,
    hot,
    bull,
    market,
    enabled,
    switches,
    nrules,
    begins,
):
    total = len(orders) * len(switches) * nrules
    scores = np.empty((len(orders), len(switches), nrules, len(begins), 4), np.float64)
    for j in prange(total):
        pair = j // (len(switches) * nrules)
        label = j % nrules
        c = (j // nrules) % len(switches)
        for y, start in enumerate(begins):
            nav = step(
                orders[pair],
                widths[pair],
                templates,
                stocks,
                sales,
                opening,
                mark,
                dates,
                hot,
                bull,
                market,
                enabled,
                switches[c],
                label,
                start,
            )
            for i in range(4):
                scores[pair, c, label, y, i] = nav[i]
    return scores


@njit(cache=True)
def step(
    order,
    windows,
    templates,
    stocks,
    sales,
    opening,
    mark,
    dates,
    hot,
    bull,
    market,
    enabled,
    switches,
    label,
    start,
):
    wallet = peak = 1.0
    units = risk = spend = 0.0
    n = w = 0
    j = sell = prior = width = -1
    high = False
    value = wallet
    for t in range(start, len(dates)):
        if prior >= 0 and sales[width, prior, t - 1] >= 0:
            sell = sales[width, prior, t - 1]
            j = stocks[width, prior, t - 1]
            spend = wallet if high else wallet * 0.5
            units = spend / opening[t, j]
            wallet -= spend
        if sell == t:
            realized = units * opening[t, j]
            n += 1
            w += int(realized > spend * (1.0 + 1.0e-12))
            wallet += realized
            j = sell = -1
        prior = -1
        if j >= 0:
            value = wallet + units * mark[t, j]
        else:
            value = wallet
            m = dates[t]
            if market[t] and wallet > 0.0 and m >= 0:
                high = switches[1, m]
                branch = channel(label, high, hot[t], bull[t])
                if branch >= 0:
                    row = order[branch, m, int(switches[0, m])]
                    if row >= 0:
                        width = windows[templates[row]]
                        if enabled[width, row, t] and stocks[width, row, t] >= 0:
                            prior = row
        peak = max(peak, value)
        risk = max(risk, 1.0 - value / peak)
    return float(n), float(w), value, risk
