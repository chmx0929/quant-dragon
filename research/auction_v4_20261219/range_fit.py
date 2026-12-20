"""在后段行情被物理截短的接口上，选取波动条件下的买价、期限和追踪方式。"""

from __future__ import annotations
from types import SimpleNamespace
from itertools import product
import json
import numpy as np
from numba import njit, prange

from .balance import clipped, lagged
from .config import CUT, HERE, OUT, filehash, base, read, table, canonical, write
from .exposure import stock
from .guarded import march, BASE, EMPTY
from .feedback import signal, feedback
from .study import cooling
from .config import states

PIN = "1eb3ecff9066aa150a66c2c80f582f96f5770a026bd39e307d173ee6dd63fa78"
KEYS = (
    "all",
    "high",
    "low",
    "very_high",
    "very_low",
    "past_high",
    "past_low",
    "style",
    "contra",
    "d20",
    "not_d20",
    "leader_high",
    "break_high",
    "leader_low",
    "break_low",
    "proportion",
)
TRAIN = (20170101, 20200101, 20220101)
TYPES = (0, 1, 5)
FIXED = {
    "plain": (0, 0, 0, 0, 0),
    "active_bid": (15, 1, 0, 0, 0),
    "time": (15, 0, 1, 0, 0),
    "short": (15, 0, -1, 0, 0),
    "trail": (15, 0, 0, 1, 0),
    "joint": (15, 1, 1, 1, 0),
    "skip_low": (2, 0, 0, 0, 1),
    "skip_high": (1, 0, 0, 0, 1),
}


def research(end):
    assert filehash(HERE / "RANGE_PLAN.md") == PIN
    x = read(until=end)
    assert (
        x.days[-1] < end
        and x.bars.sessions[-1] < end
        and len(x.days) == len(x.bars.values)
    )
    return SimpleNamespace(
        x=x,
        p=base(x),
        days=x.days,
        cool=cooling(x.frame["count"]),
        calm=states(x)[:, 14] < 0,
    )


def conditions(a, n=14, threshold=4.0):
    s = stock(a, n)[0].atr.to_numpy()
    q = lagged(a, n)
    z = clipped(s, threshold)
    lead = a.p[:, 0] > 0
    high = s >= threshold
    low = s < threshold
    m = table("style_market")
    m = m[m.day.between(a.days[0], a.days[-1])]
    np.testing.assert_array_equal(m.day, a.days)
    broad = m.spread.rolling(20).mean().to_numpy()
    d = signal(a.days, feedback(a))
    flags = np.vstack(
        (
            np.isfinite(s),
            high,
            low,
            s >= threshold + 1,
            s < threshold - 1,
            q >= threshold,
            q < threshold,
            broad > 0,
            broad <= 0,
            d > 0,
            d <= 0,
            lead & high,
            ~lead & high,
            lead & low,
            ~lead & low,
            np.isfinite(s),
        )
    )
    flags &= (a.p[:, 0] != 0) & (a.days >= 20110101)
    assert len(flags) == len(KEYS)
    return flags, z


def grid():
    rows = []
    for i, key in enumerate(KEYS):
        if key == "proportion":
            rows.extend(
                (i, b, h, t, 0)
                for b, h, t in product((-2, -1, 0, 1, 2), (-2, -1, 0, 1, 2), (-1, 0, 1))
                if b or h or t
            )
        else:
            groups = (0, 3, 5) if key.startswith("leader_") else (0, 1, 2, 4, 5)
            for b, h, t in product(
                (-100, -50, -25, 0, 25, 50), (-2, -1, 0, 1, 2), groups
            ):
                if (b or h or t) and not (key.startswith("break_") and b > 0):
                    rows.append((i, b, h, t, 0))
            if i:
                rows.append((i, 0, 0, 0, 1))
    return np.asarray([FIXED["plain"], *rows], np.int64)


@njit(cache=True)
def action(p, flags, z, row):
    key, bid, hold, trail, skip = row
    out = p.copy()
    for i in range(len(out)):
        if not flags[key, i]:
            continue
        if skip:
            out[i, 0] = 0.0
            continue
        if key == 15:
            # 4% 对应原规则。每 1 倍偏离可缩放 50 或 100 基点、2 或 4 天和 3 个百分点。
            out[i, 1] = min(0.0, p[i, 1] - round(50 * bid * (z[i] - 1)))
            out[i, 2] = max(2.0, p[i, 2] + round(2 * hold * (z[i] - 1)))
            if p[i, 3]:
                out[i, 3] = max(1.0, p[i, 3] + round(3 * trail * (z[i] - 1)))
        else:
            out[i, 1] = min(0.0, p[i, 1] + bid)
            out[i, 2] = p[i, 2] + hold
            if trail and (p[i, 0] < 0 or key == 11 or key == 13):
                # 突破原 3%。动作 1 表示取消追踪。单测领涨时可加 3% 或 5% 追踪。
                out[i, 3] = 0.0 if trail == 1 else float(trail)
    return out


@njit(cache=True, parallel=True)
def trial(days, quotes, p, cool, calm, flags, z, choices, lo, modes, rule):
    result = np.zeros((len(choices), len(lo), len(modes), 6))
    for k in prange(len(choices)):
        new = action(p, flags, z, choices[k])
        for j in range(len(lo)):
            for u in range(len(modes)):
                f = march(
                    days,
                    quotes,
                    new,
                    cool,
                    calm,
                    lo[j],
                    len(days),
                    rule,
                    modes[u],
                    EMPTY,
                )
                n = f[:, 3].sum()
                w = f[:, 4].sum()
                nav = f[-1, 0]
                dd = f[:, 2].max()
                affected = 0
                for i in range(len(f)):
                    t = i + lo[j]
                    if f[i, 7] or (not f[i, 6] and p[t, 0] != 0 and new[t, 0] == 0):
                        if (
                            new[t, 0] != p[t, 0]
                            or new[t, 1] != p[t, 1]
                            or new[t, 2] != p[t, 2]
                            or new[t, 3] != p[t, 3]
                        ):
                            affected += 1
                score = (
                    242 * np.log(nav) / len(f)
                    + 0.65 * ((w + 5) / (n + 10) - 0.5)
                    - 0.8 * dd
                )
                result[k, j, u, 0] = nav
                result[k, j, u, 1] = dd
                result[k, j, u, 2] = n
                result[k, j, u, 3] = w
                result[k, j, u, 4] = score
                result[k, j, u, 5] = affected
    return result


def run_grid(a, choices, starts=TRAIN, modes=TYPES, n=14, level=4.0):
    flags, z = conditions(a, n, level)
    return trial(
        a.days,
        a.x.bars,
        a.p,
        a.cool,
        a.calm,
        flags,
        z,
        choices,
        a.days.searchsorted(starts),
        np.array(modes),
        np.array(BASE),
    )


def choose(a):
    choices = grid()
    y = run_grid(a, choices)
    diff = y[:, :, :, 4] - y[0, :, :, 4]
    rank = diff.mean(axis=(1, 2)) - 0.5 * diff.std(axis=(1, 2))
    eligible = (
        (y[:, :, 0, 2] >= 0.8 * y[0, :, 0, 2]).all(axis=1)
        & (diff[:, :2, :2] >= -1.0e-11).all(axis=(1, 2))
        & (y[:, :, 0, 5] >= 3).all(axis=1)
        & (rank > 0)
    )
    winners = {}

    def best(mask):
        ok = eligible & mask
        return int(np.where(ok, rank, -np.inf).argmax()) if ok.any() else 0

    for key, title in enumerate(KEYS):
        winners[title] = best(choices[:, 0] == key)
    winners["best"] = best(True)
    # 相同动作在两侧及长短信号上的中位改善。没有可用方向时回到原策略。
    groups = {}
    for i, row in enumerate(choices):
        if row[0] < 11 and not row[-1]:
            groups.setdefault(tuple(row[1:]), []).append(i)
    repeat = 0
    score = 0.0
    for indices in groups.values():
        if len(indices) < 8:
            continue
        m = np.median(rank[indices])
        if m > score:
            keep = best(np.isin(np.arange(len(rank)), indices))
            if keep:
                repeat = keep
                score = m
    winners["repeat"] = repeat
    return choices, y, rank, eligible, winners


def fit():
    a = research(CUT)
    choices, y, rank, eligible, idx = choose(a)
    rows = []
    for i, (key, b, h, t, s) in enumerate(choices):
        rows.append(
            dict(
                no=i,
                condition=KEYS[key],
                bid=b,
                hold=h,
                trail=t,
                skip=s,
                value=rank[i],
                eligible=eligible[i],
                changed=y[i, 0, 0, 5],
                gain=y[i, 0, 0, 0] - 1,
                dd=y[i, 0, 0, 1],
                n=y[i, 0, 0, 2],
                wins=y[i, 0, 0, 3],
            )
        )
    write("range_development", rows)
    obj = {
        "last": int(a.days[-1]),
        "plan": PIN,
        "script": filehash(HERE / "range_fit.py"),
        "trials": len(y),
        "eligible": int(eligible.sum()),
        "ids": idx,
        "rules": {key: choices[i].tolist() for key, i in idx.items()},
        "results": {key: y[i].tolist() for key, i in idx.items()},
    }
    path = OUT / "range_choice.json"
    text = canonical(obj)
    if path.exists() and json.loads(path.read_text(encoding="utf8")) != obj:
        raise ValueError("仅可在新的临时输出目录复算")
    path.write_text(text, encoding="utf8")
    print(filehash(path), obj["last"], len(y), eligible.sum(), idx)
    print({k: v for k, v in obj["rules"].items() if idx[k]})


if __name__ == "__main__":
    fit()
