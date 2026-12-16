"""收盘前就已能知道的相对联动。直接排除判断对象和全部同群同伴。"""

from time import perf_counter
import json
import numpy as np
import pandas as pd
from numba import njit
from threadpoolctl import threadpool_limits
from . import (
    blend_grid as bg,
    guarded,
    lagged,
    links,
    panel,
    priority,
    universal_links as ul,
)
from .common import init, table, dump, digest
from ..settings import OUT, require

DIR = guarded.DIR / "specificity"
FIELDS = (
    "adjusted2",
    "companion2",
    "adjusted5",
    "companion5",
    "hits",
    "earlier",
    "anchors",
    "prototype",
    "other_proto",
    "index_proto",
    "full_stock",
)


def rescale(x):
    n = np.linalg.norm(x, axis=1, keepdims=True)
    return np.divide(x, n, out=np.zeros_like(x), where=n > 1e-9)


def split(x, y, width, check=False):
    strength, space = np.linalg.eigh(y.T @ y)
    require(strength[-width] - strength[-width - 1] > 1e-9, "共同变化边界退化")
    basis = space[:, -width:]
    a = rescale(x - (x @ basis) @ basis.T)
    b = rescale(y - (y @ basis) @ basis.T)
    if check:
        other = np.linalg.svd(y, full_matrices=False)[2][:width]
        transform = np.eye(y.shape[1]) - other.T @ other
        require(
            np.allclose(a, rescale(x @ transform), atol=1e-9, rtol=1e-9)
            and np.allclose(b, rescale(y @ transform), atol=1e-9, rtol=1e-9),
            "线性代数复算不一致",
        )
    return a, b


def reference(x, fiscal, available):
    alive = available & np.any(x != 0, axis=1)
    mask = (fiscal % 4 >= 2) & alive[:, None]
    j, k = np.where(mask)
    sums = np.zeros((mask.shape[1], x.shape[1]), np.float64)
    np.add.at(sums, k, x[j])
    return mask, mask.sum(axis=0), sums


@njit(cache=True)
def pair(a, b):
    x = 0.0
    y = 0.0
    z = 0.0
    for j in range(len(a)):
        x += a[j] * a[j]
        y += b[j] * b[j]
        z += a[j] * b[j]
    return z / np.sqrt(x * y) if x * y > 1.0e-16 else np.nan


@njit(cache=True)
def second(stock, theme, houses, rho, x, y):
    a = b = -2.0
    for i in range(len(houses)):
        if not rho[i] >= 0.35:
            continue
        h = houses[i]
        left = pair(x[stock], x[h])
        right = pair(y[theme], x[h])
        if not np.isfinite(left) or not np.isfinite(right):
            continue
        r = min(left, right)
        if r > a:
            a, b = r, a
        elif r > b:
            b = r
    return b if b > -2 else np.nan


@njit(cache=True)
def anchors(j, k, houses, rho, mask, amount, center, x, y):
    z = center[k].copy()
    n = amount[k]
    if mask[j, k]:
        z -= x[j]
        n -= 1
    for h in houses:
        if mask[h, k]:
            z -= x[h]
            n -= 1
    if n < 3:
        return n, np.nan, np.nan, np.nan
    a = b = -2.0
    for i in range(len(houses)):
        if not rho[i] >= 0.35:
            continue
        r = pair(x[houses[i]], z)
        if r > a:
            a, b = r, a
        elif r > b:
            b = r
    return n, pair(x[j], z), (b if b > -2 else np.nan), pair(y[k], z)


@njit(cache=True)
def bundle(
    jj, kk, start, firm, rho, x, y, old, prior, x2, y2, x5, y5, spikes, mask, size, base
):
    rows = np.empty((len(jj), 11), np.float64)
    for i in range(len(jj)):
        j, k = jj[i], kk[i]
        h = firm[start[i] : start[i + 1]]
        c = rho[start[i] : start[i + 1]]
        rows[i, 0] = pair(x2[j], y2[k])
        rows[i, 1] = second(j, k, h, c, x2, y2)
        rows[i, 2] = pair(x5[j], y5[k])
        rows[i, 3] = second(j, k, h, c, x5, y5)
        hits = 0
        for d in spikes[k]:
            hits += int(x2[j, d] * y2[k, d] > 0)
        rows[i, 4] = hits if np.isfinite(rows[i, 0]) else np.nan
        rows[i, 5] = pair(old[j], prior[k])
        n, s, o, p = anchors(j, k, h, c, mask, size, base, x, y)
        rows[i, 6] = n
        rows[i, 7] = s
        rows[i, 8] = o
        rows[i, 9] = p
        rows[i, 10] = pair(x[j], y[k])
    return rows


def plain(a, b):
    if not np.any(a) or not np.any(b):
        return np.nan
    return np.corrcoef(a, b)[0, 1]


def audit(own, theme, first, firm, rho, features, x, y, x2, y2, mask):
    for i in np.linspace(0, len(own) - 1, min(12, len(own)), dtype=int):
        j, k = own[i], theme[i]
        sl = slice(first[i], first[i + 1])
        h = firm[sl]
        require(j not in h and len(np.unique(h)) == len(h), "同群关系重复")
        inside = h[rho[sl] >= 0.35]
        candidates = np.setdiff1d(np.flatnonzero(mask[:, k]), np.r_[j, h])
        require(
            not np.isin(np.r_[j, h], candidates).any()
            and len(candidates) == features[i, 6],
            "财报参照存在自证",
        )
        tests = (
            [
                min(plain(x2[j], x2[r]), plain(y2[k], x2[r]))
                for r in inside
                if x2[r].any()
            ]
            if x2[j].any() and y2[k].any()
            else []
        )
        check = sorted(tests)[-2] if len(tests) > 1 else np.nan
        require(
            np.isclose(check, features[i, 1], rtol=1e-6, atol=1e-6, equal_nan=True),
            "同伴联动复算不符",
        )
        if len(candidates) >= 3:
            center = x[candidates].mean(axis=0)
            require(
                np.allclose(
                    [plain(center, x[j]), plain(center, y[k])],
                    features[i, [7, 9]],
                    rtol=1e-6,
                    atol=1e-6,
                    equal_nan=True,
                ),
                "参照组复算有误",
            )
        else:
            require(np.isnan(features[i, 7:10]).all(), "财报参照不足")


def windows(r, t):
    def f(h):
        return links.normalized(r[h - 60 : h]).astype(np.float64)

    return f(t), f(t - 60)


def build(a, z, e):
    tick = perf_counter()
    p = a.p
    firms = lagged.Book(p)
    rx = priority.residual(p)
    prices = np.load(OUT / "concept_close.npy")
    require(prices.shape == (a.stop, 323), "概念日期或列数变化")
    ry = np.full_like(prices, np.nan)
    ry[1:] = (
        prices[1:] / prices[:-1]
        - p.market[1 : len(prices), None] / p.market[: len(prices) - 1, None]
    )
    valid = p.available & p.bounded & np.isfinite(p.ret)
    offset = np.r_[0, z.same.to_numpy().cumsum()]
    require(
        z.t.min() >= 120
        and z.t.is_monotonic_increasing
        and e.link.is_monotonic_increasing
        and np.array_equal(np.bincount(e.link), z.same.to_numpy()),
        "缺少早期行情或存在无序同伴",
    )
    j = z.j.to_numpy(np.int32)
    k = z.k.to_numpy(np.int32)
    h = e.firm.to_numpy(np.int32)
    c = e.rho.to_numpy(float)
    result = np.empty((len(z), len(FIELDS)), np.float32)
    checks = []
    with threadpool_limits(1):
        for m, (t, f) in enumerate(z.groupby("t", sort=True)):
            start, end = f.index[0], f.index[-1] + 1
            x, old = windows(rx, t)
            y, prior = windows(ry, t)
            verify = m % 25 == 0 or t == z.t.iat[-1]
            x2, y2 = split(x, y, 2, verify)
            x5, y5 = split(x, y, 5, verify)
            spikes = np.ascontiguousarray(
                np.argsort(np.abs(y2), axis=1, kind="stable")[:, -8:]
            )
            mask, size, base = reference(x, firms.by_day(p.days[t]), valid[t])
            args = (j[start:end], k[start:end], offset[start : end + 1], h, c)
            data = bundle(
                *args, x, y, old, prior, x2, y2, x5, y5, spikes, mask, size, base
            )
            if verify:
                audit(*args, data, x, y, x2, y2, mask)
                checks.append(p.days[t])
            result[start:end] = data
            if m % 100 == 0:
                print(m, p.days[t], end, round(perf_counter() - tick, 2), flush=True)
    require(
        np.allclose(np.nan_to_num(result[:, -1]), z.own60, atol=1.0e-5, rtol=1e-5),
        "股票原相关系数漂移",
    )
    return pd.DataFrame(result, columns=FIELDS), checks


def load():
    record = json.loads((DIR / "audit.json").read_bytes())
    file = DIR / "metrics.parquet"
    require(
        record["pool"] == digest(ul.root() / "summary.json")
        and record["sha256"] == digest(file),
        "关联证据有变",
    )
    return pd.read_parquet(file)


def main():
    init()
    q = ul.get()
    z, e = ul.read(q)
    with bg.active("lagged"):
        a = panel.assets()
        metrics, checks = build(a, z, e)
    file = DIR / "metrics.parquet"
    table(file, metrics)
    dump(
        DIR / "audit.json",
        dict(
            rows=len(z),
            witnesses=len(e),
            checked=checks,
            sha256=digest(file),
            pool=digest(ul.root() / "summary.json"),
        ),
    )
    print(len(metrics), len(checks), int(metrics.prototype.notna().sum()), flush=True)


if __name__ == "__main__":
    main()
