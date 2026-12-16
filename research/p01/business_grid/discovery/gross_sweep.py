"""只用胜率、累计收益和最大回撤选择零成本规则。CUDA 与独立 CPU 计算逐块核对。"""

import argparse
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from numba import njit
from .. import cuda_driver
from ..settings import require
from . import assessment, gross, panel, sweep, tradepack
from .common import init

OBJ = (
    "pick22",
    "pick23",
    "pick24",
    "pick25",
    "pick26",
    "return24",
    "return25",
    "65_15",
    "full",
    "same_dd",
    "dominant",
    "both",
    "hitrate",
    "draw",
)
STATS = ("trading", "return", "strict", "dominant", "both", "annual", "total")
BODY = Path(__file__).with_name("gross_body.cuh")


def source():
    text = (sweep.HERE / "sweep.cu").read_text(encoding="utf8")
    start = text.index("    F score[Q];")
    stop = text.index("    #pragma unroll", text.index("    I counts[COUNTS]="))
    return (
        text[:start] + BODY.read_text(encoding="utf8") + "\n" + text[stop:]
    ).encode()


class Device(cuda_driver.Device):
    def compile(self, _):
        super().compile(source())


@njit(cache=True)
def assess(future, sell, params):
    ids, sale, curves, marks, cuts, when, lookup, rest, ref, first = params
    length = len(future) - 1
    eq = high = year = 1.0
    dd = 0.0
    e = future[0]
    n = w = last = lastw = before = 0
    recent = top = 1.0
    loss2 = 0.0
    few = 10**6
    score = np.full(14, -1.0, np.float64)
    annual = change = 0.0
    for y in range(5):
        finish = cuts[y] if y < 4 else length
        while e >= 0:
            key = ids[e, sell]
            d = sale[key]
            if d > finish:
                break
            curve = curves[key]
            if d > cuts[2]:
                piece = rest[lookup[key]] if when[e] < cuts[2] else curve
                loss2 = max(loss2, piece[3], 1 - recent * piece[1] / top)
                top = max(top, recent * piece[2])
                recent *= piece[0]
            dd = max(dd, curve[3], 1 - eq * curve[1] / high)
            high = max(high, eq * curve[2])
            eq *= curve[0]
            if d < length:
                w += int(curve[0] > 1 + 1e-12)
                n += 1
            e = future[d] if eq > 0 else -1
        closing = eq
        loss = dd
        if e >= 0 and when[e] < finish:
            cut = marks[e]
            closing *= cut[0]
            loss = max(loss, cut[3], 1 - eq * cut[1] / high)
        change = closing / year if year > 0 else 0.0
        if y >= first:
            few = min(few, n - before)
            if (
                n >= 12 * (1 + y - first)
                and few >= 4
                and 5 * w >= 3 * n
                and loss <= 0.2 + 1e-12
            ):
                score[y] = closing
            if y == 2 or y == 3:
                score[y + 3] = closing
        if y == 2:
            last = n
            lastw = w
        if y == 3:
            annual = change
        before = n
        year = closing
    rate = w / max(n, 1)
    late = (w - lastw) / max(n - last, 1)
    if n > 0 and w * 20 >= 13 * n and dd <= 0.15 + 1e-12:
        score[7] = eq
    score[8] = eq
    over = eq > ref[0] + 1e-10
    draw = dd <= ref[1] + 1e-12
    wins = rate >= ref[2] - 1e-12
    strict = False
    years = False
    if draw:
        score[9] = eq
    if over and draw and wins:
        score[10] = eq
        strict = rate > ref[2] + 1e-12 and dd < ref[1] - 1e-12
        if (
            recent > ref[3] + 1e-10
            and loss2 <= ref[4] + 1e-12
            and late >= ref[5] - 1e-12
        ):
            score[11] = eq
            years = annual > ref[6] + 1e-10 and change > ref[7] + 1e-10
    if over and draw:
        score[12] = rate
    if over and wins:
        score[13] = 1 - dd
    stats = np.array(
        [n > 0, over, strict, score[10] >= 0, score[11] >= 0, years, True], np.int32
    )
    return score, stats


@njit(cache=True)
def best(row, gate, limit, level, data):
    future = tradepack.next_entries(row, level, gate, limit)
    top = np.full(14, -1.0, np.float64)
    picks = np.full(14, -1, np.int32)
    counts = np.zeros(7, np.int32)
    for s in range(data[0].shape[1]):
        score, stat = assess(future, s, data)
        counts += stat
        for i in range(14):
            if score[i] > top[i]:
                picks[i] = s
                top[i] = score[i]
    return top, picks, counts


def base(scope, model=False):
    import pandas as pd

    tab = pd.read_csv(gross.DIR / "fixed/summary.csv", float_precision="round_trip")
    row = tab[(tab.algo == "online") & (tab["pool"] == scope)].iloc[0]
    if model:
        with patch.object(assessment, "ROOT", gross.DIR):
            bench = ORIGINAL(scope, True).ref
    else:
        bench = row
    return SimpleNamespace(
        vector=np.array(
            [
                bench["equity"],
                bench["dd"],
                bench["win"],
                row.late_equity,
                row.late_dd,
                row.late_win,
                row["2025_equity"],
                row["2026_equity"],
            ],
            np.float64,
        )
    )


ORIGINAL = assessment.control
ORIGINAL_QUERY = sweep.query


def entries(mode, scope, kind):
    if kind in ("rules", "lagged"):
        with patch.object(sweep, "ROOT", gross.ROOT):
            return ORIGINAL_QUERY(mode, scope, kind)
    return gross.DIR / ("entries_" + kind) / scope / mode


def location(mode, scope, kind, limit=0):
    return (
        gross.DIR / ("sweeps" if not limit else f"smoke_{limit}") / scope / kind / mode
    )


@contextmanager
def activate(control=base, query=entries, folder=gross.DIR):
    config = sweep.config

    def version(z, path):
        h = sha256(config(z, path).encode())
        for b in (
            source(),
            Path(__file__).read_bytes(),
            Path(gross.__file__).read_bytes(),
        ):
            h.update(b.replace(b"\r\n", b"\n"))
        return h.hexdigest()

    with (
        gross.frictionless(),
        patch.object(assessment, "winner", best),
        patch.object(assessment, "control", control),
        patch.object(sweep, "Device", Device),
        patch.object(sweep, "config", version),
        patch.object(sweep, "OBJ", OBJ),
        patch.object(sweep, "COUNTS", STATS),
        patch.object(sweep, "query", query),
        patch.object(sweep, "ROOT", folder),
    ):
        yield


def run(opt):
    init()
    a = panel.assets()
    opt.backend = "gpu"
    require(len(a.market) == 1192, "行情天数不符")
    with activate():
        for mode in opt.modes:
            sweep.run(a, mode, opt)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--kind", default="lagged")
    parser.add_argument(
        "--modes", nargs="+", default=["priority", "agree", "clear", "backed"]
    )
    parser.add_argument("--pool", default="all")
    parser.add_argument("--batch", type=int, default=128)
    parser.add_argument("--limit", type=int, default=0)
    run(parser.parse_args())
