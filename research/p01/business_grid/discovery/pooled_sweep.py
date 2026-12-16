"""不先挑卖点。计算买方每个坐标截至各年末的全卖方分布矩。"""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from time import perf_counter
import numpy as np
from numba import njit
from ..settings import require
from .. import cuda_driver
from . import (
    assessment,
    blend_grid as bg,
    gross,
    prior_features as pf,
    sweep,
    tradepack,
)
from .common import digest, dump, init

BATCH = 128
CHUNK = 2048
M = 37
S = 419
G = 5
N = 41472


def directory():
    return gross.DIR / "pooled"


def source():
    head = (
        (sweep.HERE / "sweep.cu").read_text(encoding="utf8").split("    F score[Q];")[0]
    )
    head = head.replace("I first, I length", "I early, I length")
    head = head.replace(
        "F *__restrict__ values, I *__restrict__ selected, I *__restrict__ stats",
        "F *__restrict__ values",
    )
    require("I early" in head and "selected" not in head, "共用内核的参数已改变")
    return (
        head + Path(__file__).with_name("pooled_body.cuh").read_text(encoding="utf8")
    ).encode()


class Device(cuda_driver.Device):
    def compile(self, _):
        super().compile(source())


@njit(cache=True)
def scores(future, data, begin, until, y):
    ids, sold, values, marks, _, when = data[:6]
    end = len(future) - 1
    row = np.empty(ids.shape[1], np.float64)
    for sell in range(len(row)):
        e = future[begin]
        cash = peak = 1.0
        n = w = 0
        dd = 0.0
        while e >= 0 and when[e] < until:
            loc = ids[e, sell]
            last = sold[loc]
            if last > until:
                assert y < 4 and until < end
                a = marks[4 * e + y]
            else:
                a = values[loc]
            dd = max(dd, 1 - cash * a[1] / peak, a[3])
            peak = max(peak, cash * a[2])
            cash *= a[0]
            if last > until:
                break
            if last < end:
                w += int(a[0] > 1 + 1.0e-12)
                n += 1
            if cash <= 0.0:
                break
            e = future[last]
        row[sell] = (
            np.log2(max(2.0**-32, cash)) + 10 * (w - 0.5 * n) / (n + 20) - 10 * dd
        )
    return row


def windows(z, early):
    n = len(z.gate[0])
    boundaries = z.b.cuts.tolist()
    if early:
        return [(0, n, 4), (int(boundaries[2]) + 1, n, 4)]
    return [(0, x, k) for k, x in enumerate([*boundaries, n])]


def check(z, sample, table, early, seed):
    rng = np.random.default_rng(seed)
    err = 0.0
    checks = 0
    for i in [0, len(table) - 1, *rng.integers(len(table), size=5)]:
        t, m, cap = i // (M * G), i // G % M, i % G
        nxt = tradepack.next_entries(sample[t], z.b.level, z.gate[m], cap)
        for k, w in enumerate(windows(z, early)):
            p = scores(nxt, z.data, *w)
            expected = np.array([p.mean(), np.mean(p * p)])
            err = max(err, np.abs(table[i, k] - expected).max())
            checks += len(p)
    require(err < 1.0e-9, f"卖方均值核验误差 {err}")
    return float(err), checks


def config(kind, mode):
    return directory() / kind / mode


def build(a, kind, mode):
    root = bg.entries(mode, "all", kind)
    b = tradepack.create(a, mode, "all", root)
    z = assessment.inputs(b, False)
    require(
        len(b.selected) == N
        and len(z.cal) == M
        and len(b.grid) == S
        and len(z.gate[0]) < 1537,
        "策略表大小变化",
    )
    require(
        b.level.dtype == np.int8 and z.gate.dtype == bool and b.ids.size < 2**31,
        "数组越界",
    )
    for arr, dt in zip(
        z.data[:-1], ("i4", "i4", "f8", "f8", "i4", "i4", "i4", "f8", "f8"), strict=True
    ):
        require(
            arr.dtype == np.dtype(dt) and arr.flags.c_contiguous, "输入数组类型错误"
        )
    return z


def evaluate(z, dev, early, folder, total, version):
    folder.mkdir(parents=True, exist_ok=True)
    b = z.b
    width = b.selected.shape[1]
    w = len(windows(z, early))
    fixed = [dev.put(x) for x in (b.level, z.gate, *z.data[:-1])]
    dynamic = dev.alloc(BATCH * width * 4)
    output = dev.alloc(BATCH * M * G * w * 2 * 8)
    start = perf_counter()
    checks = 0
    peak = 0.0
    pieces = []
    for lo in range(0, total, CHUNK):
        hi = min(total, lo + CHUNK)
        dest = folder / f"part_{lo:05}.npy"
        proof = dest.with_suffix(".json")
        if proof.exists():
            info = json.loads(proof.read_bytes())
            require(
                info["version"] == version
                and info["hi"] == hi
                and digest(dest) == info["hash"],
                "卖方分布缓存不一致",
            )
        else:
            full = np.empty((hi - lo, M, G, w, 2), np.float64)
            count = 0
            diff = 0.0
            for i in range(lo, hi, BATCH):
                j = min(hi, i + BATCH)
                row = tradepack.selected_rows(b, i, j)
                dev.put(row, dynamic)
                out = np.empty(((j - i) * M * G, w, 2), np.float64)
                dev.run(
                    "explore",
                    (len(out), 1, 1),
                    (sweep.WIDTH, 1, 1),
                    dynamic,
                    *fixed,
                    int(early),
                    width,
                    M,
                    G,
                    S,
                    output,
                )
                dev.get(out, output)
                require(
                    np.isfinite(out).all()
                    and np.all(out[..., 1] + 1.0e-9 >= out[..., 0] ** 2),
                    "分布矩异常",
                )
                err, verified = check(z, row, out, early, i + 11551)
                diff = max(err, diff)
                count += verified
                full[i - lo : j - lo] = out.reshape((j - i, M, G, w, 2))
            np.save(dest, full)
            info = dict(
                lo=lo,
                hi=hi,
                hash=digest(dest),
                version=version,
                error=diff,
                verified=count,
            )
            dump(proof, info)
        checks += info["verified"]
        peak = max(peak, info["error"])
        pieces.append(info)
        print(
            "moments", b.mode, hi, total, round(perf_counter() - start, 1), flush=True
        )
    meta = dict(
        version=version,
        files=pieces,
        rows=total,
        paths=total * M * G * S,
        verified=checks,
        maximum_error=peak,
    )
    dump(folder / "summary.json", meta)
    print("checked", b.mode, checks, peak, flush=True)


def run(a, kind, mode, limit):
    z = build(a, kind, mode)
    n = min(limit, N) if limit else N
    folder = config(kind, mode)
    if limit:
        folder = folder / ("smoke_" + str(limit))
    version = sha256(
        source()
        + Path(__file__).read_bytes().replace(b"\r\n", b"\n")
        + sweep.config(z, bg.entries(mode, "all", kind)).encode()
    ).hexdigest()
    dev = Device()
    try:
        evaluate(z, dev, kind == "proxy", folder, n, version)
    finally:
        dev.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--kinds", nargs="+", default=["proxy", "lagged"], choices=["proxy", "lagged"]
    )
    parser.add_argument("--modes", nargs="+", default=pf.ELIGIBLE)
    parser.add_argument("--limit", type=int, default=0)
    opt = parser.parse_args()
    init()
    for kind in opt.kinds:
        a = bg.sources(kind)
        with bg.active(kind):
            for mode in opt.modes:
                run(a, kind, mode, opt.limit)


if __name__ == "__main__":
    main()
