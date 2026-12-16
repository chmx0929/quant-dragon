"""三项综合目标的原 P01 全坐标，保留四种权重的最优和不设限的累计收益。"""

import argparse
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch
import numpy as np
import pandas as pd
from numba import njit, prange

from .. import by_strategy as ds, full_cross as fc, kernel, pairwise, search, summarize
from ..settings import require
from . import bridge, gross, matched, priority, static_review, three, utility
from .common import init


AXES = ("full", *utility.CHOICES)
SUFFIX = Path(__file__).with_name("combined.cuh")


def offset(values):
    return 1024.0 + np.rint(values * 1.0e8) * 1.0e-8


def hurdle(ref):
    return float(
        offset(
            utility.scores(
                float(ref["equity"]), int(ref["n"]), int(ref["w"]), float(ref["dd"])
            )[0]
        )
        + 1.0e-9
    )


def scores(flat, baseline):
    yield flat[:, 0]
    frame = pd.DataFrame(flat[:, [0, 4, 5, 1]], columns=["equity", "n", "w", "dd"])
    vector = utility.frame(frame)
    for col in vector.T:
        yield np.where(col <= -1.0e7, -np.inf, offset(col))


@njit(cache=True, parallel=True)
def matrix0(values, bmap, smap, offset0, entries, leave, flat, base_eq, threshold):
    ng, ns = len(entries) - 1, len(leave) - 1
    vals = np.full((ng, ns, 5), -1.0)
    buys = np.full((ng, ns, 5), -1, np.int32)
    sells = np.full_like(buys, -1)
    count = np.zeros((ng, ns, 3), np.int64)
    for r in prange(ng * ns):
        z, k = r // ns, r % ns
        vals[z, k, 2] = -1e9
        for i in range(entries[z], entries[z + 1]):
            b = bmap[i]
            for pos in range(leave[k], leave[k + 1]):
                j = flat[pos]
                row = values[b, smap[j]]
                eq, dd, n, w = row[0], row[1], row[4], row[5]
                vector = utility.scores(eq, n, w, dd)
                count[z, k, 0] += int(
                    1024.0 + np.rint(vector[0] * 1.0e8) * 1.0e-8 > threshold
                )
                count[z, k, 1] += int(n > 0 and eq > 0)
                count[z, k, 2] += int(eq > base_eq + 1e-10)
                for h in range(5):
                    if h > 0 and (n <= 0 or eq <= 0):
                        continue
                    current = (
                        eq
                        if h == 0
                        else 1024.0 + np.rint(vector[h - 1] * 1.0e8) * 1.0e-8
                    )
                    if current > vals[z, k, h]:
                        vals[z, k, h] = current
                        buys[z, k, h] = i + offset0
                        sells[z, k, h] = j
    return vals, buys, sells, count


def matrix(
    values, bmap, smap, offset0, entries, leave, flat, base_eq, base_dd, base_win
):
    ref = (
        pd.read_csv(fc.OUT / "fixed.csv", float_precision="round_trip")
        .set_index("mode")
        .loc["online"]
    )
    return matrix0(
        values, bmap, smap, offset0, entries, leave, flat, base_eq, hurdle(ref)
    )


def verify(raw, comp, bid, sid, weight):
    ref = (
        pd.read_csv(fc.OUT / "fixed.csv", float_precision="round_trip")
        .set_index("mode")
        .loc["online"]
    )
    for j in (0, len(bid) // 2, len(bid) - 1):
        observed = kernel.batch(comp[0][j : j + 1], *comp[1:])[0]
        vectors = list(scores(observed, ref))
        for i, z in enumerate(vectors):
            k = z.argmax()
            if np.isfinite(z[k]):
                require(
                    abs(z[k] - raw[j, 2 * i]) < 1e-9 and k == raw[j, 2 * i + 1],
                    "CPU 与 CUDA 排名分歧",
                )
            else:
                require(raw[j, 2 * i + 1] == -1, "无可行交易时的记录错误")
        totals = [
            weight[vectors[1] > hurdle(ref)].sum(),
            weight[np.isfinite(vectors[1])].sum(),
            weight[vectors[0] > ref.equity + 1.0e-10].sum(),
        ]
        require(np.array_equal(totals, raw[j, 10:]), "组合目标计数错误")


def inject(source, ref):
    text = three.inject(source, ref).decode()
    head = text.index("        bool risk=")
    end = text.index("        #pragma unroll", head)
    code = SUFFIX.read_text(encoding="utf-8")
    code = code.replace("BASE_NAV", str(ref.equity)).replace(
        "BASE_SCORE", str(hurdle(ref))
    )
    compiled = text[:head] + code + "\n" + text[end:]
    key = "if(k==4 && v>0.) pass++;"
    require(compiled.count(key) == 1, "分组统计源码发生变化")
    compiled = compiled.replace(key, f"if(k==1 && v>{hurdle(ref)}) pass++;")
    return compiled.encode()


@contextmanager
def use():
    folder = gross.DIR / "combined"
    three.prepare(folder)
    with (
        patch.object(priority, "DIR", static_review.DIR),
        patch.object(bridge, "DIR", folder),
        patch.object(search, "NAMES", AXES),
        patch.object(search, "scores", scores),
        patch.object(ds, "SIDES", ("above", "closed", "better")),
        patch.object(
            summarize, "COUNTS", ("above_count", "closed_count", "better_count")
        ),
        patch.object(pairwise, "matrix", matrix),
        patch.object(matched, "inject", inject),
        patch.object(fc, "verify_reference", verify),
    ):
        yield


def main():
    c = argparse.ArgumentParser()
    c.add_argument("task", choices=["cpu", "control", "gpu", "compare"])
    c.add_argument("--pool", default="all")
    c.add_argument("--modes", nargs="+", choices=three.MODES, default=three.MODES)
    c.add_argument("--limit", type=int, default=0)
    opt = c.parse_args()
    init()
    with use():
        bridge.cross(opt)
