"""收盘可知条件的固定策略对，全风险口径、独立年度起点及部分持仓计价。"""

import argparse
from time import perf_counter

from numba import njit, prange
import numpy as np
import pandas as pd
import zstandard

from . import (
    bank,
    gate_pairs as gp,
    line_cross as lc,
    nested,
    rank_train as tr,
    relearn as rl,
    shape_kernel as sk,
    signal_history as sh,
)
from .common import init, table, dump, digest
from ..settings import require

DIR = rl.DIR / "pairs"
SAMPLES = {
    "past": (True, (2018, 2019, 2020, 2021), 2022),
    "formation": (False, (2022, 2023, 2024), 2025),
    "recent": (False, (2022, 2023, 2024, 2025, 2026), 2027),
}
N = 577
K = 18
DTYPE = sk.DTYPE


def period(z, sample):
    early, years, end = SAMPLES[sample]
    first = z.days.searchsorted([str(y) + "0101" for y in years]).astype(np.int32)
    last = int(z.days.searchsorted(str(end) + "0101"))
    require(
        np.all(first < last) and np.all(np.diff(first) > 0) and len(z.book) == N - 1,
        "配对起点缺失",
    )
    if sample == "formation":
        require(z.days[last - 1] == "20241231", "训练时钟改变")
    return first, last


def one_leg(z, risk):
    return *z.view[3][risk - 1], *z.prices[2:]


def marks(prices, last):
    p, s, op, mark = prices
    i, t = np.where((s >= 0) & (np.arange(s.shape[1]) + 1 < last))
    summary = sk.summarize(s[i, t], np.arange(len(i)), t, p[i, t], op, mark, last)
    ans = np.zeros(s.shape + (6,), np.float64)
    ans[i, t] = summary
    require(
        np.isfinite(summary).all() and (summary[:, :4] >= 0).all(), "收益或价格无效"
    )
    return ans


@njit(cache=True, parallel=True)
def both(on, off, sold, info, starts, stop, out):
    for a in prange(len(on)):
        for b in range(len(off)):
            for h in range(len(starts)):
                t = starts[h]
                peak = eq = 1.0
                n = w = 0
                dd = 0.0
                while eq > 0 and t < stop - 1:
                    u = on[a, t]
                    v = off[b, t]
                    day = min(u, v)
                    if day + 1 >= stop:
                        break
                    chosen = np.int64(a) if u < v else np.int64(b)
                    curve = info[chosen, day]
                    dd = max(dd, curve[3], 1.0 - eq * curve[1] / peak)
                    peak = max(peak, eq * curve[2])
                    eq *= curve[0]
                    n += int(curve[4])
                    w += int(curve[5])
                    t = sold[chosen, day]
                out[h, a, b]["equity"] = eq
                out[h, a, b]["dd"] = dd
                out[h, a, b]["n"] = n
                out[h, a, b]["w"] = w


def route(states, yes, no, delay=0):
    require(delay >= 0 and delay < len(states), "迟延越界")
    flip = states if delay == 0 else np.r_[np.zeros(delay, dtype=bool), states[:-delay]]
    ids = np.where(flip, yes, no).astype(np.int32)
    ids[ids == N - 1] = -1
    return ids


def check(z, prices, yes, no, axis, starts, stop, arr):
    plans = np.stack(
        [route(z.view[2][:, axis], a, b) for a, b in zip(yes, no, strict=True)]
    )
    for y, start in enumerate(starts):
        curves = tr.simulate(plans, np.ones_like(plans, bool), *prices, start, stop)
        manual = bank.observe(*curves, 0, stop - start)
        auto = arr[y, yes, no]
        require(
            np.allclose(
                manual,
                np.column_stack([auto[k] for k in DTYPE.names]),
                rtol=1e-10,
                atol=1e-10,
            ),
            "组合持仓逐日核验失败",
        )
    return len(starts) * len(plans)


def run(z, sample, limit=0):
    tic = perf_counter()
    starts, stop = period(z, sample)
    names = z.view[1]
    root = DIR / ("pilot" if limit else "all") / sample
    root.mkdir(exist_ok=True, parents=True)
    table(root / "book.csv", z.book.rename_axis("expert").reset_index())
    table(
        root / "states.csv",
        pd.DataFrame(z.view[2][:stop], columns=names).assign(day=z.days[:stop]),
    )
    ids = np.arange(N, dtype=np.int32)
    ids[-1] = -1
    rng = np.random.default_rng(202612160624)
    count = tests = 0
    hashes = {}
    for risk in (1, 2, 3):
        prices = one_leg(z, risk)
        info = marks(prices, stop)
        for axis in range(limit or K):
            on, off = gp.jumps(z.view[2][:, axis], ids, prices[1])
            arr = np.empty((len(starts), N, N), dtype=DTYPE)
            both(on, off, prices[1], info, starts, stop, arr)
            require(
                (arr["n"] >= arr["w"]).all()
                and (arr["w"] >= 0).all()
                and np.isfinite(arr["equity"]).all()
                and (arr["equity"] >= 0).all()
                and (arr["dd"] >= 0).all()
                and (arr["dd"] <= 1).all(),
                "结果范围异常",
            )
            yes = np.r_[14, 14, 259, 86, 576, 576, 173, rng.integers(0, N, 17)]
            no = np.r_[14, 259, 14, 14, 576, 14, 173, rng.integers(0, N, 17)]
            count += check(z, prices, yes, no, axis, starts, stop, arr)
            tests += arr.size
            rel = f"{risk}_{axis}.zst"
            dest = root / rel
            dest.write_bytes(lc.archive(arr.tobytes()))
            hashes[rel] = digest(dest)
            if axis % 4 == 0 or axis + 1 == (limit or K):
                print(
                    sample,
                    risk,
                    axis,
                    count,
                    tests,
                    round(perf_counter() - tic, 2),
                    flush=True,
                )
    require(tests == (limit or K) * 3 * N * N * len(starts), "配对遗漏")
    dump(
        root / "audit.json",
        dict(
            sample=sample,
            starts=starts.tolist(),
            stop=stop,
            tests=tests,
            checks=count,
            files=hashes,
            states=names,
            source=digest(__file__),
        ),
    )


def read(sample, risk, axis, pilot=False):
    root = DIR / ("pilot" if pilot else "all") / sample
    path = nested.read(root, f"{risk}_{axis}.zst")
    blob = zstandard.ZstdDecompressor().decompress(path.read_bytes())
    return np.frombuffer(blob, DTYPE).reshape(len(SAMPLES[sample][1]), N, N)


def main():
    init()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()
    require(0 <= args.limit <= K, "条件数量越界")
    a = sh.original(True)
    run(a, "past", args.limit)
    b = sh.original(False)
    require(a.book.equals(b.book) and a.view[1] == b.view[1], "跨段规则不一致")
    del a
    run(b, "formation", args.limit)
    run(b, "recent", args.limit)


if __name__ == "__main__":
    main()
