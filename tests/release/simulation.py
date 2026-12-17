"""按日期单向回放。信号行包含未来行情，只有已下单后走到该交易日才可以访问。"""

from __future__ import annotations

from dataclasses import dataclass, astuple
from pathlib import Path
import hashlib
import numpy as np
from numba import njit

HERE = Path(__file__).resolve().parent
SAMPLE = {
    "main": "fdecdffb7420e4d90d07b0d329369912a7f54665cd08092e552cceffda6fad65",
    "early": "6ba91cf2b9fa1771df5cddcabd176268105c02804380c0ef12e8ff7a985fafd5",
}
MODES = ("matched", "direct_only", "one_tick", "later", "locked", "adverse")
COLUMNS = "nav cash drawdown sold win gain held order veto fraction bought paid trigger limit sale".split()


@dataclass(frozen=True)
class Policy:
    # 0 表示不启用后置门。头两个价格折让以万分位表示，止盈回撤以百分点表示。
    ma: float = 0
    a_cap: int = 0
    b_cap: int = 0
    a_hold: int = 6
    a_trail: int = 0
    a_profit: int = 0
    b_hold: int = 4
    b_trail: int = 3
    b_profit: int = 0
    # 1 分支滚动复利，2 分支多窗口多数，3 账户回撤，4 两分支合并滚动。
    risk: int = 0
    k: int = 0
    low: float = 0.25
    normal: float = 0.5

    def vector(self):
        return np.array(astuple(self), dtype=np.float64)


BASE = dict(
    v3=Policy(),
    dyn12=Policy(risk=1, k=12),
    ma5=Policy(ma=5),
    both=Policy(ma=5, risk=1, k=12),
)


def read(early=False):
    tag = "early" if early else "main"
    file = HERE / "sample" / (tag + ".npz")
    if hashlib.sha256(file.read_bytes()).hexdigest() != SAMPLE[tag]:
        raise ValueError("回放样本摘要不符")
    with np.load(file, allow_pickle=False) as data:
        d = {key: data[key] for key in data.files}
    assert np.all(np.diff(d["days"]) > 0)
    assert (
        " ".join(d["fields"])
        == "ref op high low close upper lower factor mark allowed sale valid auction opened st"
    )
    return d


def inputs(d):
    return d["days"], d["legs"], d["features"][:, 12].copy(), d["quotes"]


@njit
def shrink(rule, k, dd, history, count, side):
    if rule == 0:
        return False
    if rule == 3:
        return dd + 1e-11 >= k / 100.0
    if rule == 4:
        side = 2
    n = count[side]
    if n < k:
        return False
    if rule == 2:
        votes = 0
        for m in (4, 8, 12):
            acc = 1.0
            for h in range(n - m, n):
                acc *= history[side, h]
            votes += int(acc < 1 - 1e-11)
        return votes >= 2
    acc = 1.0
    for h in range(n - k, n):
        acc *= history[side, h]
    return acc < 1 - 1e-11


@njit
def unsupported(q, day, mode):
    return mode == 5 or not q[12] or (mode == 1 and day < 20250116)


@njit
def walk(days, legs, ma, quotes, lo, hi, mode, p, keep):
    """每个评估区间独立从空仓开始。跨年不重置账户或分支样本。"""
    log = np.zeros((hi - lo if keep else 0, 15))
    memory = np.empty((3, hi - lo))
    count = np.zeros(3, np.int64)
    nav = cash = peak = 1.0
    maximum = units = cost = top = fraction = 0.0
    fills = wins = sales = 0
    pending = lot = due = -1
    for t in range(lo, hi):
        sold = win = buy = veto = order = why = 0
        gain = limit = paid = sale = 0.0
        day = days[t]
        if pending >= 0:
            assert pending == t - 1 and lot < 0
            q = quotes[pending, 6]
            ref, op, high, low, upper, lower, factor = (
                q[0],
                q[1],
                q[2],
                q[3],
                q[5],
                q[6],
                q[7],
            )
            cap = p[1] if legs[pending] == 2903 else p[2]
            if (
                q[9]
                and 0 < lower < ref < upper < 9999900
                and lower <= op <= upper
                and low > 0
                and factor > 0
            ):
                limit = min(
                    (int(ref) * (10000 + int(cap)) - 1) // 10000, int(upper) - 1
                )
                if limit >= lower and low < limit:
                    paid = min(
                        limit,
                        high if unsupported(q, day, mode) else op + int(mode == 2),
                    )
                    cash_used = cash * fraction * paid / limit
                    cost = top = paid * 0.01 * factor
                    units = cash_used / cost
                    cash -= cash_used
                    lot = pending
                    due = -1
                    buy = 1
                    fills += 1
            pending = -1
        value = 0.0
        if lot >= 0:
            age = t - lot
            if not 0 < age < quotes.shape[1] - 5:
                raise ValueError("行情样本不足以完成持仓回放")
            q = quotes[lot, 5 + age]
            if 0 <= due <= t:
                assert age >= 2 and not buy
                px = -1.0
                if q[10]:
                    px = q[13]
                    if q[1] > 0 and q[3] > 0 and unsupported(q, day, mode):
                        px = max(q[6], q[3]) * 0.01 * q[7]
                    elif mode == 2 and q[1] > 0 and q[6] > 0:
                        px = max(q[6], q[1] - 1) * 0.01 * q[7]
                elif mode != 4 and q[11] and q[6] > 0 and q[1] == q[6] and q[2] > q[6]:
                    px = q[6] * 0.01 * q[7]
                if px >= 0:
                    sale = px
                    cash += px * units
                    gain = px / cost - 1.0
                    idx = int(legs[lot] != 2903)
                    for a in (idx, 2):
                        memory[a, count[a]] = 1 + gain
                        count[a] += 1
                    sold = 1
                    win = int(gain > 1e-11)
                    sales += 1
                    wins += win
                    lot = due = -1
            if lot >= 0:
                mark = q[8]
                if not np.isfinite(mark) or mark < 0:
                    raise ValueError("缺少持仓收盘价")
                value = units * mark
                top = max(top, mark)
                if due < 0:
                    i = 3 if legs[lot] == 2903 else 6
                    if age >= p[i]:
                        why = 1
                    elif p[i + 1] > 0 and mark <= top * (1.0 - p[i + 1] * 0.01 + 1e-11):
                        why = 2
                    elif p[i + 2] > 0 and mark >= cost * (
                        1.0 + p[i + 2] * 0.01 - 1e-11
                    ):
                        why = 3
                    if why:
                        due = t + 1 + int(mode == 3)
        nav = cash + value
        peak = max(peak, nav)
        dd = 1.0 - nav / peak
        maximum = max(maximum, dd)
        # 本交易日的卖出完成后才会计算下一单。投票和滚动净值只访问已经平仓的样本。
        if lot < 0 and legs[t]:
            if p[0] > 0 and legs[t] == 2903 and ma[t] < p[0]:
                veto = 1
            else:
                pending = t
                order = 1
                weak = shrink(
                    int(p[9]), int(p[10]), dd, memory, count, int(legs[t] != 2903)
                )
                fraction = p[11] if weak else p[12]
        if keep:
            row = (
                nav,
                cash,
                dd,
                float(sold),
                float(win),
                gain,
                float(int(lot >= 0)),
                float(order),
                float(veto),
                fraction if order else 0.0,
                float(buy),
                paid,
                float(why),
                limit,
                sale,
            )
            for j in range(15):
                log[t - lo, j] = row[j]
    return nav, maximum, sales, wins, fills, log


def replay(d, policy, start=20200101, end=20261231, mode="matched"):
    import pandas as pd

    days = d["days"]
    lo, hi = days.searchsorted([start, end + 1])
    if hi <= lo:
        raise ValueError("空区间")
    *_, log = walk(*inputs(d), lo, hi, MODES.index(mode), policy.vector(), True)
    return pd.DataFrame(
        log, index=days[lo:hi].astype(int), columns=COLUMNS
    ).rename_axis("day")


def metrics(frame, initial=1.0):
    nav = frame.nav.to_numpy()
    peak = np.maximum.accumulate(np.maximum(initial, nav))
    n = int(frame.sold.sum())
    w = int(frame.win.sum())
    return dict(
        n=n,
        w=w,
        win=w / n if n else 0,
        gain=nav[-1] / initial - 1,
        dd=max(1 - nav / peak),
        held=int(frame.held.sum()),
        buy=int(frame.bought.sum()),
        orders=int(frame.order.sum()),
        veto=int(frame.veto.sum()),
        small=int(((frame.fraction > 0) & (frame.fraction < 0.5)).sum()),
    )


def compare():
    import pandas as pd

    folder = HERE / "reference"
    data = read(), read(True)
    nav = pd.read_csv(folder / "nav.csv", index_col="day")
    total = pd.read_csv(folder / "totals.csv")
    for r in total.itertuples():
        path = replay(
            data[int(r.window < 20170101)], BASE[r.name], r.window, mode=r.mode
        )
        result = metrics(path)
        np.testing.assert_allclose(
            [result[x] for x in ("n", "w", "gain", "dd", "held")],
            [r.n, r.w, r.gain, r.dd, r.holding_days],
            rtol=0,
            atol=2e-10,
            err_msg=f"{r.window} {r.name} {r.mode}",
        )
        if r.window == 20200101 and r.mode == "matched":
            assert path.index.equals(nav.index)
            np.testing.assert_allclose(path.nav, nav[r.name], rtol=0, atol=2e-10)
    print(f"OK {len(total)} accounts, {nav.size} daily marks")


if __name__ == "__main__":
    compare()
