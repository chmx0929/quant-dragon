"""P01 全部原始坐标。极值和约束统一用胜率、累计收益和每日最大回撤。"""

import argparse
from contextlib import contextmanager
from pathlib import Path
from shutil import copyfile
from unittest.mock import patch

import numpy as np
from numba import njit, prange
import pandas as pd

from .. import by_strategy as ds, pairwise, search, summarize
from ..settings import require
from . import gross, bridge, matched, priority, static_review
from .common import init, table, digest

AXES = ("full", "risk", "draw", "hitrate", "dominant")
MODES = (
    "online",
    "priority",
    "backed",
    "agree",
    "clear",
    "static_priority",
    "static_strict",
)
BODY = Path(__file__).with_name("three.cuh")


def scores(flat, baseline):
    eq, dd = flat[:, 0], flat[:, 1]
    n, w = flat[:, 4], flat[:, 5]
    hit = w / np.maximum(n, 1)
    risk = (n > 0) & (dd <= baseline["dd"] + 1e-12)
    better = eq > baseline["equity"] + 1e-10
    up = hit >= baseline["win"] - 1e-12
    yield eq
    yield np.where(risk, eq, -np.inf)
    yield np.where(better & up, np.rint((1 - dd) * 1e11) * 1e-11, -np.inf)
    yield np.where(better & risk, hit, -np.inf)
    yield np.where(better & risk & up, eq, -np.inf)


@njit(cache=True, parallel=True)
def matrix(
    values, bmap, smap, offset, entries, leave, flat, base_eq, base_dd, base_win
):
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
                hit = w / max(1.0, n)
                risk = n > 0 and dd <= base_dd + 1e-12
                better = eq > base_eq + 1e-10
                up = hit >= base_win - 1e-12
                higher = better and risk and up
                count[z, k, 0] += int(higher)
                count[z, k, 1] += int(risk)
                count[z, k, 2] += int(better)
                current = (
                    eq,
                    eq if risk else -1.0,
                    np.rint((1 - dd) * 1e11) * 1e-11 if better and up else -1e9,
                    hit if better and risk else -1.0,
                    eq if higher else -1.0,
                )
                for h in range(5):
                    if current[h] > vals[z, k, h]:
                        vals[z, k, h] = current[h]
                        buys[z, k, h] = i + offset
                        sells[z, k, h] = j
    return vals, buys, sells, count


def inject(source, ref):
    text = source.decode().replace("\r\n", "\n")
    head = text.index("        double nav=1.")
    tail = text.index("        #pragma unroll", head)
    unit = BODY.read_text(encoding="utf-8")
    for token, val in [
        ("BASE_DD", ref.dd),
        ("BASE_NAV", ref.equity),
        ("BASE_N", int(ref.n)),
        ("BASE_W", int(ref.w)),
    ]:
        require(token in unit, "缺少参照阈值")
        unit = unit.replace(token, str(val))
    text = text[:head] + unit + "\n" + text[tail:]
    text = text.replace("13.55989340342811", str(ref.equity))
    require("BASE_" not in text and "nc>=80" not in text, "旧目标仍在")
    return text.encode()


def prepare(folder):
    root = gross.DIR
    controls = pd.read_csv(root / "fixed/summary.csv", float_precision="round_trip")
    others = pd.read_csv(bridge.DIR / "summary.csv", float_precision="round_trip")
    source = others[others.algo.str.startswith("recent_")]
    table(
        folder / "fixed/summary.csv", pd.concat([controls, source], ignore_index=True)
    )
    for name in source.algo.unique():
        src = bridge.DIR / (name + ".parquet")
        out = folder / src.name
        if not out.exists() or digest(out) != digest(src):
            copyfile(src, out)


@contextmanager
def use():
    directory = gross.DIR / "three"
    prepare(directory)
    with (
        patch.object(priority, "DIR", static_review.DIR),
        patch.object(bridge, "DIR", directory),
        patch.object(search, "NAMES", AXES),
        patch.object(search, "scores", scores),
        patch.object(ds, "SIDES", ("dominant", "risk", "better")),
        patch.object(
            summarize, "COUNTS", ("dominant_count", "risk_count", "better_count")
        ),
        patch.object(pairwise, "matrix", matrix),
        patch.object(matched, "inject", inject),
    ):
        yield


def main():
    c = argparse.ArgumentParser()
    c.add_argument("task", choices=["cpu", "control", "gpu", "compare"])
    c.add_argument("--pool", default="all")
    c.add_argument("--modes", nargs="+", choices=MODES, default=MODES)
    c.add_argument("--limit", type=int, default=0)
    opt = c.parse_args()
    init()
    with use():
        bridge.cross(opt)
