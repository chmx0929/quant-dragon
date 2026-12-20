"""人为设置订单故障与无信息开关对照。给定的概率是情景，不能解释为真实发生率。"""

from __future__ import annotations
import numpy as np
from numba import njit, prange
from .config import write, DIRECT, CUT
from .guarded import BASE, RULE, History, march, EMPTY

SCENES = ("common", "extra", "second", "passive", "shared_and_extra")
SEED = 3370451


@njit(cache=True, parallel=True)
def perturb(days, q, p, cool, calm, lo, draws, cut, scene, v0, variants):
    out = np.zeros((len(draws), len(variants), 6))
    for i in prange(len(draws)):
        failures = np.zeros((len(days), 3))
        for t in range(lo, len(days)):
            if scene == 0 or scene == 4:
                failures[t, 0] = 1 if draws[i, t - lo, 0] < cut else 0
                failures[t, 2] = failures[t, 0]
        h = march(days, q, p, cool, calm, lo, len(days), v0, 0, failures)
        for t in range(lo, len(days)):
            if scene != 0 and draws[i, t - lo, 1] < cut:
                failures[t, 1] = 3 if scene == 3 else 1
            if scene in (1, 3, 4) and draws[i, t - lo, 2] < cut and failures[t, 2] == 0:
                failures[t, 2] = 3 if scene == 3 else 2
        for j in range(len(variants)):
            f = march(days, q, p, cool, calm, lo, len(days), variants[j], 0, failures)
            out[i, j, 0] = f[-1, 0] / h[-1, 0] - 1.0
            out[i, j, 1] = h[-1, 0]
            out[i, j, 2] = f[-1, 0]
            out[i, j, 3] = np.max(f[:, 2]) - np.max(h[:, 2])
            out[i, j, 4] = f[:, 4].sum() / max(1.0, f[:, 3].sum()) - h[
                :, 4
            ].sum() / max(1.0, h[:, 3].sum())
            out[i, j, 5] = np.max(f[:, 2])
    return out


@njit(cache=True, parallel=True)
def placebo(days, q, p, cool, calm, lo, random_c, random_s, rule):
    out = np.zeros((len(random_c), 3))
    for i in prange(len(random_c)):
        for k in range(3):
            b = cool if k == 1 else random_c[i]
            a = calm if k == 0 else random_s[i]
            f = march(days, q, p, b, a, lo, len(days), rule, 0, EMPTY)
            out[i, k] = f[-1, 0]
    return out


def shifts(a, s, draws=2048):
    """每年内整体循环平移开关，保留激活率与大部分成串形态。严禁把重排路径当可执行信号。"""
    lo = a.days.searchsorted(s)
    target = a.run(s, RULE)[-1, 0]
    base = a.run(s, BASE)[-1, 0]
    rng = np.random.default_rng(SEED + s)
    n = len(a.days)
    c = np.zeros((draws, n), bool)
    v = np.zeros((draws, n), bool)
    for year in np.unique(a.days[lo:] // 10000):
        idx = np.flatnonzero((a.days // 10000 == year) & (a.days >= s))
        for orig, z in [(a.cool, c), (a.calm, v)]:
            j = (
                np.arange(len(idx)) + rng.integers(0, len(idx), size=(draws, 1))
            ) % len(idx)
            z[:, idx] = orig[idx[j]]
    z = placebo(a.days, a.x.bars, a.p, a.cool, a.calm, lo, c, v, np.array(RULE))
    rows = []
    for k, name in enumerate(("bid", "offer", "both")):
        r = z[:, k]
        rows.append(
            dict(
                start=s,
                shift=name,
                n=draws,
                actual=target / base - 1,
                median=np.median(r / base - 1),
                better=(r >= target - 1e-10).mean(),
                q05=np.quantile(r / base - 1, 0.05),
                q95=np.quantile(r / base - 1, 0.95),
            )
        )
    return rows


def failures(a, s, draws=4096):
    rng = np.random.default_rng(SEED + s)
    lo = a.days.searchsorted(s)
    variants = {
        "mature": RULE,
        "all_bid": (1.0, 50, 25, 2, 1),
        "quarter": (0.25, 50, 25, 2, 1),
        "sell": (0.0, 50, 25, 2, 1),
    }
    data = []
    samples = rng.random((draws, len(a.days) - lo, 3), dtype=np.float32)
    for i, label in enumerate(SCENES):
        for rate in (0.005, 0.01, 0.02, 0.05):
            z = perturb(
                a.days,
                a.x.bars,
                a.p,
                a.cool,
                a.calm,
                lo,
                samples,
                rate,
                i,
                np.array(BASE),
                np.array(list(variants.values())),
            )
            for j, name in enumerate(variants):
                r = z[:, j]
                logdiff = np.log1p(r[:, 0])
                data.append(
                    dict(
                        start=s,
                        tag=name,
                        scenario=label,
                        assumed=rate,
                        draws=draws,
                        log_advantage=logdiff.mean(),
                        mean=r[:, 0].mean(),
                        median=np.median(r[:, 0]),
                        loss=(r[:, 0] < 0).mean(),
                        worse=(r[:, 3] > 1.0e-11).mean(),
                        win_drop=(r[:, 4] < -1.0e-11).mean(),
                        dd95=np.quantile(r[:, 5], 0.95),
                        lower=np.quantile(r[:, 0], 0.05),
                        upper=np.quantile(r[:, 0], 0.95),
                    )
                )
    return data


if __name__ == "__main__":
    a = History()
    p, stress = [], []
    for s in (20200101, CUT, DIRECT):
        p += shifts(a, s)
        stress += failures(a, s)
    print(write("placebo", p).round(4).to_string(index=False))
    z = write("outages", stress)
    print(
        z[(z.tag == "mature") & (z.assumed == 0.01)][
            ["start", "scenario", "log_advantage", "loss", "worse", "dd95"]
        ]
        .round(4)
        .to_string(index=False)
    )
