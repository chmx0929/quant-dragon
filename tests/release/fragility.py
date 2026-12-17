"""漏单、单笔影响和时间块重采样。仅比较已冻结的候选，不能据此优化参数。"""

import numpy as np
import pandas as pd

from .search import shortlist
from .simulation import read, walk, inputs
from .study import save


def diagnostics():
    blocks = []
    d = read()
    args = inputs(d)
    lo, hi = d["days"].searchsorted(20200101), len(d["days"])
    records = []
    keys = ("v3", "both", "risk1_ma", "risk2_ma", "discount_ma")
    policies = shortlist()
    rng = np.random.default_rng(21337)
    for mode in (0, 1):
        base = {}
        for name in keys:
            p = policies[name]
            v, dd, n, w, _, log = walk(*args, lo, hi, mode, p.vector(), True)
            base[name] = np.diff(np.log(np.r_[1.0, log[:, 0]]))
            for flag, jobs in (
                ("miss", np.flatnonzero(log[:, 10])),
                ("restore", np.flatnonzero((log[:, 9] > 0) & (log[:, 9] < 0.5))),
            ):
                for j in jobs:
                    if flag == "miss":
                        i = j + lo - 1
                        saved = args[3][i, 6, 9]
                        args[3][i, 6, 9] = 0
                        try:
                            v1, dd1, n1, w1, _, _ = walk(
                                *args, lo, hi, mode, p.vector(), False
                            )
                        finally:
                            args[3][i, 6, 9] = saved
                    else:
                        i = j + lo
                        # 仅本单恢复满额。分支依据个股盈亏，与预算独立。
                        assert p.risk in (1, 2)
                        end = np.flatnonzero(log[j:, 3])
                        if j + 1 >= len(log) or not log[j + 1, 10] or not len(end):
                            continue
                        end = end[0] + j
                        nav = log[:, 0].copy()
                        nav[j : end + 1] = nav[j] + 2 * (log[j : end + 1, 0] - nav[j])
                        nav[end + 1 :] *= nav[end] / log[end, 0]
                        v1, dd1, n1, w1 = (
                            nav[-1],
                            max(1 - nav / np.maximum.accumulate(np.maximum(1, nav))),
                            n,
                            w,
                        )
                    records.append(
                        dict(
                            scenario=flag,
                            name=name,
                            mode=mode,
                            signal=d["days"][i],
                            symbol=d["symbols"][i],
                            n=n1,
                            w=w1,
                            gain=v1 - 1,
                            dd=dd1,
                        )
                    )
        # 成对循环移动区块，保存同期依赖。固定历史策略路径，不能消除多次试验造成的偏差。
        for length in (20, 60, 120):
            n = hi - lo
            origins = rng.integers(n, size=(5000, (n + length - 1) // length))
            for name in keys[1:]:
                for other in ("v3", "both"):
                    if name == other:
                        continue
                    diff = base[name] - base[other]
                    csum = np.r_[0.0, np.cumsum(np.r_[diff, diff[:length]])]
                    lengths = np.full(origins.shape[1], length)
                    lengths[-1] = n - length * (len(lengths) - 1)
                    alt = (csum[origins + lengths] - csum[origins]).sum(axis=1)
                    print(
                        mode,
                        length,
                        name,
                        other,
                        "%.3f [%.3f,%.3f] %.3f"
                        % (
                            diff.sum(),
                            *np.quantile(alt, [0.025, 0.975]),
                            (alt > 0).mean(),
                        ),
                    )
                    blocks.append(
                        dict(
                            name=name,
                            vs=other,
                            mode=mode,
                            length=length,
                            delta=diff.sum(),
                            lower=np.quantile(alt, 0.025),
                            upper=np.quantile(alt, 0.975),
                            positive=(alt > 0).mean(),
                        )
                    )
    save("blocks.csv", pd.DataFrame(blocks))
    frame = pd.DataFrame(records)
    # 保留单次遗漏影响最大的事件和分位数，不保存逐次账户。
    reduced = []
    for (name, mode, scenario), g in frame.groupby(["name", "mode", "scenario"]):
        peak = g.loc[g.dd.idxmax()]
        low = g.loc[g.gain.idxmin()]
        reduced.append(
            dict(
                name=name,
                mode=mode,
                event=scenario,
                count=len(g),
                min_gain=low.gain,
                median_gain=g.gain.median(),
                max_dd=peak.dd,
                worst_return_signal=low.signal,
                worst_dd_signal=peak.signal,
                worst_dd_stock=peak.symbol,
            )
        )
    save("fragility.csv", pd.DataFrame(reduced))


if __name__ == "__main__":
    diagnostics()
