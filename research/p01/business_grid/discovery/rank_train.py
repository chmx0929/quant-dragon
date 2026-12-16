"""按当时已经发生的表现，从所有方法和五种名次分配中再选择。"""

import argparse
from time import perf_counter
import numpy as np
import pandas as pd
from numba import njit, prange
from . import (
    bank,
    nested,
    rank_records as rec,
    rank_switch as rs,
    rank_proof as proof,
    smooth,
    single_rank as sr,
)
from .common import init, digest, dump, table
from ..settings import require

DIR = sr.DIR / "training"
VERSIONS = ("动态25", "动态50", "动态全", "首位全", "次位全")
FAMILY = ("SCR", "S", "C", "R")
RACES = ((0,), (1,), (2,), (3, 4), (0, 1, 2, 3, 4))
METHODS = ("多窗平均", "多窗最弱", "最近两年", "起始至今")
AXES = (
    "cycle",
    "window",
    "basis",
    "shrink",
    "gate",
    "threshold",
    "margin",
    "state",
    "penalty",
    "choice",
)


def masks(days, base):
    z = base[base["update"].isin(days)].copy()
    ix = days.searchsorted(z["update"].to_numpy())
    require(ix[0] == 0 and (z.through <= z["update"]).all(), "观察时间冲突")
    count = np.diff(np.r_[ix, len(days)])
    pick = np.repeat(z.second.to_numpy(), count)
    portion = np.repeat(z.positive.to_numpy(), count)
    always = np.ones(len(days), bool)
    return np.stack([pick, pick, pick, ~always, always]), np.stack(
        [portion > 0.25 + 1e-12, portion > 0.5 + 1e-12, always, always, always]
    )


@njit(parallel=True, cache=True)
def simulate(routes, full, picks, sold, opening, mark, start, stop):
    value = np.empty((len(routes), stop - start))
    n = np.empty((len(routes), stop - start), np.int16)
    w = np.empty_like(n)
    for i in prange(len(routes)):
        old = -1
        sell = -1
        held = -1
        units = cost = 0.0
        cash = 1.0
        won = closed = 0
        for t in range(start, stop):
            if old >= 0 and sold[old, t - 1] >= 0:
                sell = sold[old, t - 1]
                held = picks[old, t - 1]
                cost = cash if full[i, t - 1] else 0.5 * cash
                units = cost / opening[t, held]
                cash -= cost
            if sell == t:
                realized = units * opening[t, held]
                cash += realized
                closed += 1
                won += int(realized > cost * (1.0 + 1e-12))
                held = sell = -1
            old = -1
            if held >= 0:
                value[i, t - start] = cash + units * mark[t, held]
            else:
                value[i, t - start] = cash
                j = routes[i, t]
                if j >= 0 and cash > 0 and picks[j, t] >= 0:
                    old = j
            n[i, t - start] = closed
            w[i, t - start] = won
    return value, n, w


def prepared(data, keys, mask, full):
    left = sr.prepare(keys, data["order"], data["flags"], 0)
    right = sr.prepare(keys, data["order"], data["flags"], 1)
    size = len(keys)
    start = data["args"][-2]
    raw = np.full((len(mask), size, left.shape[1]), -1, np.int16)
    raw[:, :, start:] = np.where(
        mask[:, None, :], right[None, :, start:], left[None, :, start:]
    )
    amount = np.ones((len(mask), left.shape[1]), bool)
    amount[:, start:] = full
    return simulate(
        raw.reshape(-1, left.shape[1]), np.repeat(amount, size, axis=0), *data["args"]
    )


def collect():
    tic = perf_counter()
    base = proof.clock()
    q, old = rec.source(True)
    q2, new = rec.source(False)
    require(q.equals(q2), "名单变动")
    masks0 = masks(old["days"], base)
    masks1 = masks(new["days"], base)
    with np.load(nested.read(rec.DIR, "marks.npz")) as z:
        expected = z["values"]
        ends = z["stops"]
        observed = z["observed"]
        signals = z["signal"]
        checkpoint = np.flatnonzero(signals >= "20220101")
        require(
            np.array_equal(old["days"], z["prior"])
            and np.array_equal(new["days"], z["days"]),
            "观察日历变动",
        )
    keys = q[["group", "gate"]].to_numpy(np.int32)
    measures = np.empty(
        (len(VERSIONS), len(q), len(checkpoint), len(rec.LENGTHS)), dtype=float
    )
    hot = []
    for start in range(0, len(keys), 1024):
        block = keys[start : start + 1024]
        left = prepared(old, block, *masks0)
        right = prepared(new, block, *masks1)
        all0 = smooth.stitching([left], [right])[0]
        probe = rec.reverse(*all0, ends[checkpoint], np.array(rec.LENGTHS))
        same = probe.reshape(
            len(VERSIONS), len(block), len(checkpoint), len(rec.LENGTHS), 4
        )
        require(
            np.allclose(
                same[-2:],
                expected[:, start : start + len(block)][:, :, checkpoint],
                rtol=1e-10,
                atol=1e-10,
            ),
            "固定名次变动",
        )
        for m in (0, 12, 24, 36, 48, 59):
            last = ends[checkpoint[m]]
            through = [a[:, :last] for a in all0]
            for k, width in enumerate(rec.LENGTHS):
                begin = 0 if not width else last - width
                stats = bank.observe(*through, begin, last)
                require(
                    np.allclose(stats, probe[:, m, k], rtol=1e-10, atol=1e-10),
                    "截断重算偏差",
                )
        measures[:, start : start + len(block)] = rec.scores(same)
        # 记录整段和每年从空仓开始的账户。独立运行用于核对已知排名。
        for data, early, prepared_batch, which in (
            (old, True, left, masks0),
            (new, False, right, masks1),
        ):
            days = data["days"]
            count = len(days)
            summary = bank.observe(*prepared_batch, 0, count)
            hot.append(
                pd.DataFrame(summary, columns=bank.DAILY).assign(
                    begin=2018 if early else 2022,
                    idx=np.tile(np.arange(start, start + len(block)), len(VERSIONS)),
                    version=np.repeat(np.arange(len(VERSIONS)), len(block)),
                )
            )
        del all0, left, right, probe, same
        print(start + len(block), round(perf_counter() - tic, 1), flush=True)
    summary = pd.concat(hot, ignore_index=True)
    summary["plan"] = summary.idx.map(q.plan)
    for name, year in [("past", 2018), ("recent", 2022)]:
        ref = pd.read_parquet(
            nested.read(rs.DIR.parent / "exposure" / name, "scores.parquet")
        )
        for version, scheme in enumerate((24, 0, 9252)):
            wanted = ref[(ref.begin == year) & (ref.scheme == scheme)].set_index("plan")
            actual = summary[
                (summary.version == version) & (summary.begin == year)
            ].set_index("plan")
            require(
                np.allclose(
                    actual.loc[wanted.index, bank.DAILY],
                    wanted[bank.DAILY],
                    atol=1e-10,
                    rtol=1e-10,
                ),
                "联合方案未复现",
            )
    dest = DIR / "records"
    table(dest / "population.parquet", summary)
    np.savez_compressed(
        dest / "metrics.npz",
        values=measures,
        days=new["days"],
        signal=signals[checkpoint],
        cutoff=observed[checkpoint],
        ranks=masks1[0],
        weights=masks1[1],
    )
    dump(
        dest / "audit.json",
        dict(
            count=len(q),
            versions=VERSIONS,
            files={s: digest(dest / s) for s in ("population.parquet", "metrics.npz")},
        ),
    )
    print(measures.shape, round(perf_counter() - tic, 2), flush=True)


def main():
    init()
    parser = argparse.ArgumentParser()
    parser.add_argument("task", choices=["collect"])
    args = parser.parse_args()
    if args.task == "collect":
        collect()


if __name__ == "__main__":
    main()
