"""批量计算各窗口交易记录。结果必须逐值重现参考排序。"""

from contextlib import contextmanager
from time import perf_counter
from unittest.mock import patch
import numpy as np
from numba import njit, prange
from . import bank, nested, relearn as rl, regime as rg, smooth
from .common import init, digest, dump
from ..settings import require

DIR = rl.DIR / "batch"


@njit(cache=True, parallel=True)
def summaries(nav, n, w, ends, widths):
    out = np.empty((len(widths), len(ends), len(nav), 4), np.float64)
    for i in prange(len(nav)):
        for d in range(len(ends)):
            end = ends[d]
            high = -1.0
            draw = 0.0
            prev = -1
            for j in range(len(widths)):
                start = max(0, end - widths[j])
                before = nav[i, start - 1] if start else 1.0
                if start != prev:
                    high = before
                    draw = 0.0
                    for t in range(start, end):
                        high = max(high, nav[i, t])
                        if high > 0:
                            draw = max(draw, 1.0 - nav[i, t] / high)
                    prev = start
                out[j, d, i, 0] = n[i, end - 1] - (n[i, start - 1] if start else 0)
                out[j, d, i, 1] = w[i, end - 1] - (w[i, start - 1] if start else 0)
                out[j, d, i, 2] = nav[i, end - 1] / before if before > 0 else 0.0
                out[j, d, i, 3] = draw
    return out


def grade(data):
    n, w, nav, dd = np.moveaxis(data, -1, 0)
    g = np.log2(np.maximum(1.0e-150, nav))
    h = 10.0 * (w - 0.5 * n) / np.maximum(1, n + 20.0)
    raw = g + h - 10.0 * dd
    return np.where((n <= 0) | (nav <= 0) | ~np.isfinite(raw), -1e8, raw)


def raw(bundle, pts, prefix):
    dates = prefix + np.where(pts > 0, pts + 1, 0)
    out = np.empty((len(rg.WINDOWS), len(pts), len(bundle), len(bundle[0][0]), 2))
    for k, obs in enumerate(bundle):
        v = summaries(*obs, dates, np.asarray(rg.WINDOWS))
        out[:, :, k, :, 0] = grade(v)
        out[:, :, k, :, 1] = v[:, :, :, 0]
    return out


def view(bundle, end, width):
    start = max(0, end - width) if width else 0
    return grade(np.stack([bank.observe(*q, start, end) for q in bundle]))


@njit(cache=True)
def medians(values, groups):
    source = np.empty(len(groups), np.float64)
    out = np.full_like(values, -1e8)
    ids = np.unique(groups)
    for i in range(len(values)):
        for tag in ids:
            at = 0
            for j in range(len(groups)):
                if groups[j] == tag and values[i, j] > -1e7:
                    source[at] = values[i, j]
                    at += 1
            if at == 0:
                continue
            num = np.median(source[:at])
            for j in range(len(groups)):
                if groups[j] == tag and values[i, j] > -1e7:
                    out[i, j] = num
    return out


def regularize(v, template):
    mid = medians(v, template)
    u = np.asarray(smooth.SHRINK)[None, :, None]
    return ((1 - u) * v[:, None] + u * mid[:, None]).reshape(-1, v.shape[1])


def regular(scores, template):
    c = medians(scores, template)
    return np.where(scores > -1e7, (scores + c) * 0.5, -1e8)


@contextmanager
def faster():
    with (
        patch.object(rg, "raw", raw),
        patch.object(rg, "regular", regular),
        patch.object(smooth, "regularize", regularize),
        patch.object(smooth, "view", view),
    ):
        yield


def main():
    init()
    tic = perf_counter()
    a, b = rl.raw(True), rl.raw(False)
    obs = rg.shadow(a.view, None)
    pts = np.arange(314, 1200, 31)
    first = raw(obs, pts, 0)
    require(np.array_equal(first, rg.raw(obs, pts, 0)), "月度统计值不同")
    rng = np.random.default_rng(20261216)
    for _ in range(60):
        labels = rng.integers(0, 8, 576)
        x = rng.normal(size=(3, 576))
        x[rng.random(size=x.shape) < 0.4] = -1e8
        require(
            np.array_equal(regular(x, labels), rg.regular(x, labels))
            and np.array_equal(regularize(x, labels), smooth.regularize(x, labels)),
            "组内中位数不一致",
        )
    print("direct", round(perf_counter() - tic, 1), flush=True)
    with faster():
        data, radio = rl.replay(a, b, DIR / "original", original=True, verbose=True)
    root = rl.DIR / "control"
    for file in ("daily.parquet", "ledger.parquet", "polls.csv", "scores.csv"):
        require(
            digest(nested.read(root, file))
            == digest(nested.read(DIR / "original", file)),
            "完整复算差异 " + file,
        )
    dump(
        DIR / "validation.json",
        dict(
            elapsed=round(perf_counter() - tic, 3),
            count=len(data),
            monthly=len(radio),
            source=digest(__file__),
        ),
    )
    print("verified", len(data), len(radio), round(perf_counter() - tic, 1), flush=True)


if __name__ == "__main__":
    main()
