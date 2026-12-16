"""固定参数邻域。收盘选股同次日开盘及退出分离，完整正交网格和多轴扰动共用账户。"""

from time import perf_counter
import argparse
from itertools import product
from types import SimpleNamespace
from scipy.stats import qmc
import numpy as np
import pandas as pd
from numba import njit, prange
from . import (
    decision_set as ds,
    decision_cross as dc,
    full_tape as ft,
    tape_check as tc,
    witness_axes as wa,
    witness_history as wh,
    witness_fringe as wf,
)
from .common import init, table, digest, dump
from ..settings import require

DIR = wh.DIR / "interactions"
FOCUS = "X66_1_0"
AXES = {
    "lo": (7, 8, 9),
    "hi": (11, 12, 13),
    "votes": (2, 3, 4),
    "fall": (-8.25, -8.0, -7.75),
    "r5": (2.75, 3, 3.25),
    "location": (0.525, 0.55, 0.575),
    "look": (9, 10, 11),
    "volume": (1.70, 1.75, 1.80),
    "push": (5.4, 5.6, 5.8),
    "hot": (49, 50, 51),
    "count": (79, 80, 81),
    "advance": (0.49, 0.50, 0.51),
    "rise": (-0.1, 0, 0.1),
    "body": (-0.1, 0, 0.1),
    "amount": (0.6, 0.7, 0.8),
    "mv": (750, 800, 850),
    "price": (1.8, 2, 2.2),
    "ma20": (-0.25, 0, 0.25),
    "dollars": (0.9, 1, 1.1),
    "absolute": (2.8, 3.0, 3.2),
    "upper": (9.7, 9.8, 9.9),
    "others": (-0.1, 0, 0.1),
    "peers": (0.475, 0.5, 0.525),
    "ma": (-0.25, 0, 0.25),
    "before": (3.75, 4.0, 4.25),
    **{f"{group}{k}": (0.9, 1.0, 1.1) for group, k in product(("a", "b"), range(5))},
}
FORMAT = tuple(AXES)
MODES = ("grid", "independent", "majority", "half", "exact", "omit")
SEED = 202612160720
TUNE = (
    ("c_r5", "ge", "r5"),
    ("location", "gt", "location"),
    ("r1", "gt", "rise"),
    ("body", "ge", "body"),
    ("amount", "ge", "amount"),
    ("mv", "le", "mv"),
    ("price", "gt", "price"),
    ("c_ma20", "gt", "ma20"),
)
ALT = (
    ("r1", "gt", "push"),
    ("amount", "ge", "dollars"),
    ("price", "ge", "absolute"),
    ("r1", "lt", "upper"),
    ("companions", "gt", "others"),
    ("participation", "ge", "peers"),
)


@njit(cache=True, parallel=True)
def select(rows, dt, match, levels, components, requirement, profile, need, weights, n):
    out = np.full((len(requirement), n), -1, np.int32)
    for i in prange(len(requirement)):
        top = np.full(n, -np.inf)
        v = requirement[i]
        for k in range(len(rows)):
            if (match[k] & v) != v or levels[k, profile[i]] < need[i]:
                continue
            score = 0.0
            for a in range(5):
                score += weights[i, a] * components[k, a]
            t = dt[k]
            if np.float32(score) > top[t]:
                top[t] = np.float32(score)
                out[i, t] = rows[k]
    return out


def decoded(x, name):
    return x[:, FORMAT.index(name)].astype(int)


def values(x, name):
    return np.array(AXES[name])[decoded(x, name)]


def assemble(z, active):
    m = z.frame
    # 保留未激活分支的原始候选，以便逐日核对两侧。
    eligible = ((m.score >= 49) & (m["count"] >= 79)).to_numpy()
    valid = active & eligible[z.daysnum]
    x = z.points
    records = []
    for first, settings in [(True, TUNE), (False, ALT)]:
        allow = valid.copy()
        if first:
            allow = (
                allow
                & x.weak.eq(0).to_numpy()
                & x.agreed.eq(1).to_numpy()
                & z.verdict[1]
            )
        match = np.zeros(len(x), np.uint32)
        for k, (field, op, key) in enumerate(settings):
            valid_row = np.zeros(len(x), bool)
            for j, v in enumerate(AXES[key]):
                selected = wa.REL[op](x[field].to_numpy(), v)
                valid_row |= selected
                match[selected] |= 1 << (3 * k + j)
            allow &= valid_row
        rows = np.flatnonzero(allow).astype(np.int32)
        if first:
            returns = np.stack([z.span[w].yesterday[rows] for w in range(7, 14)])
            flags = []
            for lo, hi, fall, omit in product(
                AXES["lo"], AXES["hi"], AXES["fall"], (False, True)
            ):
                choose = [k - 7 for k in range(lo, hi + 1) if k != 10 or not omit]
                flags.append(np.sum(returns[choose] < fall, axis=0))
        else:
            flags = []
            for w, t, now, old in product(
                AXES["look"], AXES["volume"], AXES["ma"], AXES["before"]
            ):
                a = z.span[w]
                flags.append(
                    (a.volume[rows] > t) & (a.ma[rows] > now) & (a.old[rows] < old)
                )
        level = np.asarray(flags, np.uint8).T.copy()
        keep = level.max(axis=1) >= (2 if first else 1)
        rows = rows[keep]
        parts = wa.strength(x.iloc[rows], 1 if first else 2)
        weights = np.stack(list(parts.values()), axis=1).copy()
        records.append((rows, z.daysnum[rows], match[rows], level[keep], weights))
    return records


def components(case, stage):
    b = wh.read(case, stage)
    z = b.z
    z.span = {w: ft.width(stage, w) for w in range(7, 14)}
    active, ok = (
        ds.available(z, 2) if case == "base" else ds.evidence(z, dc.PRIMARY[case])
    )
    mat = assemble(z, active)
    rule = b.methods.set_index("algo").loc[FOCUS]
    require(
        rule.state == 2 and np.array_equal(z.switches[2], z.frame.advance >= 0.50),
        "宽度状态口径不符",
    )
    baseline = b.pos.ids[[rule.yes, rule.no]]
    hats = np.stack(
        [
            ((z.frame.score >= h) & (z.frame["count"] >= limit)).to_numpy()
            for h, limit in product(AXES["hot"], AXES["count"])
        ]
    )
    sw = np.stack([(z.frame.advance >= t).to_numpy() for t in AXES["advance"]])
    out = SimpleNamespace(records=mat, rows=baseline, gate=hats, switch=sw, approved=ok)
    del z.span
    return z, out


def ballots(x, kind):
    size = values(x, "hi") - values(x, "lo") + 1
    if kind in ("majority", "omit"):
        return (size - int(kind == "omit")) // 2 + 1
    if kind == "half":
        return (size + 1) // 2
    if kind == "exact":
        return np.full(len(x), 3, np.int32)
    return values(x, "votes")


def choices(z, d, x, mode, first):
    terms = TUNE if first else ALT
    record = d.records[int(not first)]
    group = "a" if first else "b"
    weights = np.stack([values(x, group + str(k)) for k in range(5)], axis=1)
    req = np.zeros(len(x), np.uint32)
    for k, (_, _, key) in enumerate(terms):
        req |= (1 << (3 * k + decoded(x, key))).astype(np.uint32)
    if first:
        cols = ["lo", "hi", "fall"]
        need = ballots(x, mode)
    else:
        cols = ["look", "volume", "ma", "before"]
        need = np.ones(len(x), np.int32)
    position = np.zeros(len(x), np.int32)
    for c in cols:
        position = position * 3 + decoded(x, c)
    if first:
        position = position * 2 + int(mode == "omit")
    return select(*record, req, position, need, weights, len(z.days))


def grid(limit=12):
    base = np.ones((3**limit, len(AXES)), np.int8)
    times = np.arange(len(base))
    for k in range(limit):
        base[:, k] = times % 3
        times //= 3
    return base


def offsets(size=16):
    draws = qmc.Sobol(len(AXES), scramble=True, seed=SEED).random_base2(size)
    return (draws * 3).astype(np.int8)


def trial(z, d, raw, mode, exact_grid=False):
    # 开盘之前只使用收盘账本。控制行永远在首位，后续比较包含无成交的候选。
    x = raw.copy()
    if mode == "exact":
        x[:, 0:3] = 1
    ids = [d.rows]
    offset = 2
    paths = []
    gate = decoded(x, "hot") * 3 + decoded(x, "count")
    for first in (True, False):
        if exact_grid:
            # 轴的低位在前，因此投影只需要 729 和 27 个入场参数。
            length = 6 if first else 3
            sub = np.ones((3**length, len(AXES)), np.int8)
            cols = slice(0, 6) if first else slice(6, 9)
            sub[:, cols] = grid(length)[:, :length]
            picks = choices(z, d, sub, mode, first)
            k = sum(v * 3**n for n, v in enumerate(x[:, cols].T.astype(np.int32)))
            j = k + gate * len(picks)
            orders = np.where(d.gate[:, None, :], picks[None, :, :], -1).reshape(
                -1, len(z.days)
            )
        else:
            picks = choices(z, d, x, mode, first)
            j = np.arange(len(x), dtype=np.int32)
            orders = np.where(d.gate[gate], picks, -1)
        ids.append(orders)
        paths.append(j + offset)
        offset += len(orders)
    index = np.vstack(ids)
    caps = np.r_[3, 0, np.full(len(ids[1]), 3), np.full(len(ids[2]), 0)]
    exits = np.where(caps == 3, 245, 183)
    p, s = tc.fills(z, index, d.approved, caps, exits)
    detail = pd.DataFrame(
        dict(
            yes=np.r_[0, paths[0]],
            no=np.r_[1, paths[1]],
            state=np.r_[1, decoded(x, "advance")],
            control=0,
        )
    )
    center = np.flatnonzero((x == 1).all(axis=1))
    if len(center) and mode != "omit":
        require(
            np.array_equal(index[[paths[0][center[0]], paths[1][center[0]]]], d.rows),
            "中心拟单不符",
        )
    return SimpleNamespace(
        prices=(p, s, z.opening, z.mark), cases=detail, gates=d.switch
    )


def sample(z, d, mode, size=16):
    full = mode == "grid"
    draws = grid() if full else offsets(size)
    step = len(draws) if full else 4096
    result = []
    checks = 0
    for lo in range(0, len(draws), step):
        sub = draws[lo : lo + step]
        y = trial(z, d, sub, mode, full)
        out, verified = wf.evaluate(z, y)
        checks += verified
        out = out[out.variant > 0].copy()
        out["variant"] += lo - 1
        result.append(out)
    result = pd.concat(result, ignore_index=True)
    return draws, result, checks


def launch(case, stage, where, small=False):
    tic = perf_counter()
    z, d = components(case, stage)
    print(
        case,
        stage,
        "universe",
        *[len(f[0]) for f in d.records],
        round(perf_counter() - tic, 1),
        flush=True,
    )
    path = DIR / case / stage
    for kind in where:
        if small:
            sample(z, d, kind, 8) if kind != "grid" else wf.evaluate(
                z, trial(z, d, grid(6), kind, True)
            )
            print("checked", kind, round(perf_counter() - tic, 2), flush=True)
            continue
        draws, results, count = sample(z, d, kind)
        dest = path / kind
        dest.mkdir(exist_ok=True, parents=True)
        table(dest / "paths.parquet", results)
        np.savez_compressed(dest / "actions.npz", params=draws, fields=np.array(FORMAT))
        dump(
            dest / "audit.json",
            dict(
                stage=stage,
                case=case,
                mode=kind,
                axes=AXES,
                variants=len(draws),
                paths=len(results),
                checks=count,
                source=digest(__file__),
                engine=digest(wf.__file__),
                files={
                    name: digest(dest / name)
                    for name in ["actions.npz", "paths.parquet"]
                },
            ),
        )
        print(
            stage, kind, len(results), count, round(perf_counter() - tic, 1), flush=True
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=dc.PRIMARY)
    parser.add_argument("stage", choices=["recent", "past"])
    parser.add_argument("--small", action="store_true")
    parser.add_argument("--modes", nargs="+", choices=MODES, default=MODES)
    args = parser.parse_args()
    init()
    launch(args.case, args.stage, args.modes, args.small)


if __name__ == "__main__":
    main()
