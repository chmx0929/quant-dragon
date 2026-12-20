"""成对重放每月空仓启动、逐单遗漏和穿价证据压力。不固定原路径后续机会。"""

from __future__ import annotations

import numpy as np
import pandas as pd
from numba import njit, prange

from .config import filehash, HERE, write, CUT, DIRECT
from .balance import MAIN, weighted, ROUTES, plans as balance
from .feedback import plans
from .guarded import History, BASE, march
from .penetration import stricter
from .stability import pair

SEAL = "0e2f23bad865d59a786cf4965d0536b3809fcbb1a71f9dd8897444c987856748"
STRESS = {
    "v4": ("v4", "plain"),
    "active": ("v4", "active"),
    "balance": ("v4", "balance"),
    "calm": ("v4", "calm_only"),
    "D20": ("v4", "d20"),
    "D20half": ("v4", "d20half"),
    "confirmed": ("v4", "matched"),
    "mature": ("mature", "plain"),
    "both": ("mature", "d20"),
    "both_half": ("mature", "d20half"),
}
SEED = 782516


def scenarios(a):
    assert filehash(HERE / "STRESS_PLAN.md") == SEAL
    k, meta = plans(a)
    k["balance"] = balance(a)[0]["balance"]
    return {
        tag: (weighted(a, k[name]), ROUTES[route], k[name])
        for tag, (route, name) in STRESS.items()
    }


def quick(f):
    w = f[:, 4].sum()
    n = f[:, 3].sum()
    return dict(
        gain=f[-1, 0] - 1,
        dd=f[:, 2].max(),
        win=w / max(1, n),
        w=int(w),
        n=int(n),
        log_ann=np.log(f[-1, 0]) * 242 / len(f),
        score=242 * np.log(f[-1, 0]) / len(f)
        + 0.65 * ((w + 5) / (n + 10) - 0.5)
        - 0.8 * f[:, 2].max(),
    )


def compare(v, g):
    return dict(
        **g,
        relative=(g["gain"] + 1) / (v["gain"] + 1) - 1,
        dd_delta=g["dd"] - v["dd"],
        win_delta=g["win"] - v["win"],
        score_delta=g["score"] - v["score"],
    )


def windows(a, variants, early):
    begin = "2011-01-01" if early else "2017-01-01"
    until = pd.Timestamp("2017-01-01") if early else pd.Timestamp("2026-12-01")
    rows = []
    for date in pd.date_range(begin, until, freq="MS"):
        s = int(date.strftime("%Y%m%d"))
        for step in (12, 24, 36):
            stop = date + pd.DateOffset(months=step)
            if stop > until:
                continue
            end = int(stop.strftime("%Y%m%d"))
            for mode in ("matched", "direct", "miss"):
                v = quick(a.run(s, BASE, mode, end))
                for tag, (b, rule, k) in variants.items():
                    if tag == "v4":
                        continue
                    h = quick(b.run(s, rule, mode, end))
                    rows.append(
                        dict(start=s, months=step, mode=mode, tag=tag, **compare(v, h))
                    )
    return rows


def groups(rows, prefix="resilience", include=("D20half", "D20", "both", "active")):
    f = pd.DataFrame(rows)
    summary = []
    for period, lo, hi in [
        ("early", 20110101, 20170101),
        ("full", 20170101, 20270101),
        ("main", MAIN, 20270101),
        ("recent", CUT, 20270101),
        ("direct", DIRECT, 20270101),
    ]:
        sample = f[f.start.between(lo, hi - 1)]
        for (tag, mode, n), q in sample.groupby(["tag", "mode", "months"]):
            up = q.relative > 1e-10
            down = q.relative < -1e-10
            worse = q.dd_delta > 1e-10
            safe = up & ~worse & (q.win_delta >= -1e-10)
            summary.append(
                dict(
                    period=period,
                    months=n,
                    mode=mode,
                    tag=tag,
                    n=len(q),
                    up=up.sum(),
                    down=down.sum(),
                    same=len(q) - up.sum() - down.sum(),
                    score_up=(q.score_delta > 1e-10).sum(),
                    no_worse=safe.sum(),
                    dd_worse=worse.sum(),
                    worst=q.relative.min(),
                    worst_dd=q.dd_delta.max(),
                    median=q.relative.median(),
                    when=q.loc[q.relative.idxmin(), "start"],
                )
            )
    write(
        prefix + "_months",
        f[(f["mode"] == "matched") & f.tag.isin(include)],
    )
    return write(prefix + "_windows", summary)


def faults(a, variants, start):
    compact, detail = [], []
    ref = a.run(start, BASE)
    for tag, (b, r, k) in variants.items():
        target = b.run(start, r)
        for kind, event, slot in [("buy", 10, 0), ("sell", 3, 2), ("second", 18, 1)]:
            if kind == "second" and tag not in ("both", "both_half", "mature"):
                continue
            ids = np.flatnonzero((target[:, event] > 0) | (ref[:, event] > 0))
            sample = []
            shock = np.zeros((len(a.days), 3))
            for i in ids:
                t = a.days.searchsorted(start) + i
                shock[t, slot] = 1.0
                v = quick(a.run(start, BASE, shock=shock))
                f = quick(b.run(start, r, shock=shock))
                shock[t, slot] = 0.0
                rec = dict(
                    start=start,
                    tag=tag,
                    kind=kind,
                    day=int(a.days[t]),
                    v4=v["gain"],
                    v4dd=v["dd"],
                    **compare(v, f),
                )
                sample.append(rec)
            frame = pd.DataFrame(sample)
            if frame.empty:
                continue
            compact.append(
                dict(
                    start=start,
                    tag=tag,
                    kind=kind,
                    n=len(frame),
                    loss=(frame.relative < -1e-10).sum(),
                    worse_dd=(frame.dd_delta > 1.0e-10).sum(),
                    worse_score=(frame.score_delta < -1.0e-10).sum(),
                    worst_gain=frame.gain.min(),
                    worst_dd=frame.dd.max(),
                    worst_relative=frame.relative.min(),
                    min_gain_day=frame.loc[frame.gain.idxmin(), "day"],
                    max_dd_day=frame.loc[frame.dd.idxmax(), "day"],
                    worst_day=frame.loc[frame.relative.idxmin(), "day"],
                )
            )
            if tag in ("v4", "active", "D20half", "D20", "both", "both_half"):
                detail += sample
    return compact, detail


def penetrated(a, variants, s):
    data = []
    for kind, threshold in [
        ("fen", 1),
        ("fen", 2),
        ("fen", 3),
        ("bp", 25),
        ("bars", 2),
        ("bars", 3),
        ("bars", 5),
        ("missing", 1),
    ]:
        x, miss = stricter(a, s, BASE, kind, threshold)
        for tag, (b, r, k) in variants.items():
            f, failed = stricter(b, s, r, kind, threshold)
            data.append(
                dict(
                    start=s,
                    tag=tag,
                    kind=kind,
                    threshold=threshold,
                    base_fail=len(miss),
                    fail=len(failed),
                    **pair(x, f),
                )
            )
    return data


@njit(cache=True, parallel=True)
def joint(days, bars, p, weights, cool, calm, lo, rules, random, rate, extra):
    result = np.zeros((len(random), len(rules), 5))
    for i in prange(len(random)):
        orig = np.zeros((len(days), 3))
        other = np.zeros((len(days), 3))
        for t in range(lo, len(days)):
            if random[i, t - lo, 0] < rate:
                orig[t, 0] = orig[t, 2] = other[t, 0] = other[t, 2] = 1.0
            if random[i, t - lo, 1] < extra:
                other[t, 1] = 1.0
            if random[i, t - lo, 2] < extra and other[t, 2] == 0:
                other[t, 2] = 2.0
        for j in range(len(rules)):
            plan = p.copy()
            for t in range(lo, len(days)):
                plan[t, 5] *= weights[j, t]
                plan[t, 6] *= weights[j, t]
            f = march(
                days,
                bars,
                plan,
                cool,
                calm,
                lo,
                len(days),
                rules[j],
                0,
                other if rules[j, 0] or rules[j, 3] else orig,
            )
            result[i, j, 0] = f[-1, 0]
            result[i, j, 1] = f[:, 2].max()
            result[i, j, 2] = f[:, 4].sum() / max(1.0, f[:, 3].sum())
            result[i, j, 3] = f[:, 10].sum()
            result[i, j, 4] = f[:, 12].sum()
    return result


def random_miss(a, variants, s, draws=4096):
    rng = np.random.default_rng(SEED + s)
    lo = a.days.searchsorted(s)
    weights = np.array([k for b, r, k in variants.values()])
    rules = np.array([r for b, r, k in variants.values()], float)
    # 列 0 为全体共同晨核故障，另两列只对新增第二档和议价卖单施压。
    random = rng.random((draws, len(a.days) - lo, 3), dtype=np.float32)
    rows = []
    for common, extra in (
        (0.0, 0.0),
        (0.01, 0.0),
        (0.01, 0.01),
        (0.03, 0.03),
        (0.05, 0.05),
    ):
        out = joint(
            a.days,
            a.x.bars,
            a.p,
            weights,
            a.cool,
            a.calm,
            lo,
            rules,
            random[:1] if common == 0 else random,
            common,
            extra,
        )
        for j, (tag, (b, r, k)) in enumerate(variants.items()):
            if common == 0:
                base = b.run(s, r)
                np.testing.assert_allclose(
                    out[0, j, :2], [base[-1, 0], base[:, 2].max()], atol=1e-10
                )
                continue
            delta = out[:, j, 0] / out[:, 0, 0] - 1
            dd = out[:, j, 1] - out[:, 0, 1]
            win = out[:, j, 2] - out[:, 0, 2]
            rows.append(
                dict(
                    start=s,
                    tag=tag,
                    common=common,
                    extra=extra,
                    draws=draws,
                    below=(delta < -1e-10).mean(),
                    median=np.median(delta),
                    lo=np.quantile(delta, 0.025),
                    hi=np.quantile(delta, 0.975),
                    higher_dd=(dd > 1e-10).mean(),
                    lower_win=(win < -1e-10).mean(),
                    dd95=np.quantile(out[:, j, 1], 0.95),
                    gain05=np.quantile(out[:, j, 0] - 1, 0.05),
                )
            )
    return rows


def run():
    allrows, summary, detail, depth, outages = [], [], [], [], []
    for early in (False, True):
        a = History(early)
        policies = scenarios(a)
        allrows += windows(a, policies, early)
        for s in (20110101,) if early else (MAIN, CUT, DIRECT):
            compact, individual = faults(a, policies, s)
            summary += compact
            detail += individual
            if not early:
                depth += penetrated(a, policies, s)
                outages += random_miss(a, policies, s)
    v = groups(allrows)
    write("resilience_missing", summary)
    write("resilience_days", detail)
    write("resilience_depth", depth)
    write("resilience_outages", outages)
    print(
        v[(v["mode"] == "matched") & (v.period == "main") & (v.months == 12)][
            ["tag", "n", "up", "down", "same", "no_worse", "dd_worse", "worst"]
        ]
        .round(4)
        .to_string(index=False)
    )


if __name__ == "__main__":
    run()
