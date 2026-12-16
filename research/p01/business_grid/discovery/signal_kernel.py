"""观察排序后，只执行收盘已确定的首选。直接重启不同年份。"""

import numpy as np
from numba import njit, prange


@njit(cache=True)
def schedule(index, source, leaders, share, gates, signals, market, target):
    row = index // len(source)
    cycles = source[index % len(source)]
    n = signals.shape[-1]
    # 前四种选固定名次，另外两种允许在收盘时根据是否有计划选择下一名。
    ids = np.full((6, n), -1, np.int16)
    ready = np.zeros((2, n), np.bool_)
    for t in range(n):
        h = cycles[t]
        if h < 0:
            continue
        count, positive = share[row, h]
        ready[0, t] = positive * 4 > count
        ready[1, t] = positive * 2 > count
        for slot in range(4):
            who = leaders[row, h, slot]
            if who >= 0 and gates[target, who, t] and signals[who, t] >= 0:
                ids[slot, t] = who
                if ids[4, t] < 0:
                    ids[4, t] = who
                if slot < 2:
                    ids[5, t] = who
    return ids, ready


@njit(cache=True)
def deploy(positions, ready, market, policy):
    # 有效路径使用对应的市场状态决定名次、是否放大比例，不读取明早报价。
    route = np.empty(positions.shape[1], np.int16)
    size = np.ones(len(route), np.bool_)
    for t in range(len(route)):
        if policy < 6:
            which = policy
        elif policy < 12:
            j = (policy - 6) // 2
            flag = ready[(policy - 6) % 2, t]
            size[t] = flag
            which = j if j < 2 else int(flag)
        else:
            sw = (policy - 12) // 4
            use = market[t, sw]
            variation = (policy - 12) % 4
            which = int(use) if variation < 3 else int(not use)
            if variation == 1 or variation == 3:
                size[t] = use
            if variation == 2:
                which = 0 if use else -1
        route[t] = positions[which, t] if which >= 0 else -1
    return route, size


@njit(cache=True)
def metrics(route, full, picks, sold, opening, mark, start):
    old = sell = held = -1
    cash = peak = value = 1.0
    closed = won = 0
    risk = cost = units = 0.0
    for t in range(start, len(route)):
        if old >= 0 and sold[old, t - 1] >= 0:
            sell = sold[old, t - 1]
            held = picks[old, t - 1]
            cost = cash if full[t - 1] else 0.5 * cash
            units = cost / opening[t, held]
            cash -= cost
        if sell == t:
            val = units * opening[t, held]
            cash += val
            closed += 1
            won += int(val > cost * (1.0 + 1.0e-12))
            held = sell = -1
        old = -1
        if held >= 0:
            value = cash + mark[t, held] * units
        else:
            value = cash
            if cash > 0:
                old = route[t]
        peak = max(peak, value)
        risk = max(risk, 1.0 - value / peak)
    return float(closed), float(won), value, risk


@njit(cache=True, parallel=True)
def curves(
    indices,
    clocks,
    leaders,
    share,
    gates,
    picks,
    sold,
    opening,
    mark,
    market,
    starts,
    policies,
):
    ng = len(gates)
    output = np.empty((len(indices), ng, policies, len(starts), 4))
    for i in prange(len(indices)):
        ordinal = indices[i]
        for gate in range(ng):
            ids, ready = schedule(
                ordinal, clocks, leaders, share, gates, picks, market, gate
            )
            for v in range(policies):
                route, high = deploy(ids, ready, market, v)
                for j in range(len(starts)):
                    output[i, gate, v, j] = metrics(
                        route, high, picks, sold, opening, mark, starts[j]
                    )
    return output
