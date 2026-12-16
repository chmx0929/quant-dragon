"""逐笔列出所有同时满足价格群与业务优先级的可用概念，保留每一位同伴。"""

from time import perf_counter
import json
import numpy as np
import pandas as pd
from numba import njit
from threadpoolctl import threadpool_limits
from . import cohorts, lagged, links, priority, gross, blend_grid as bg
from .common import table, dump, digest, init
from .. import peers
from ..settings import require

FIELDS = "row k same rho1 rho2 clear proof same_ret same_up own60 own20 supports sources ranked viafit industry60 index_sector partial momentum".split()
PEERS = "link firm rho proof fitted ret".split()
PRIMARY = [
    "row",
    "clear",
    "ranked",
    "cap_business",
    "cap_cohort",
    "rho2",
    "own60",
    "momentum",
    "k",
]


def folder():
    return gross.DIR / "alignment"


def order(z):
    q = z.assign(
        cap_business=np.minimum(3, z.supports), cap_cohort=np.minimum(4, z.same)
    )
    return q.sort_values(
        PRIMARY, ascending=[True, *([False] * 7), True]
    ).index.to_numpy()


@njit(cache=True)
def calculate(
    t,
    rows,
    cols,
    locks,
    age,
    sector,
    valid,
    bad,
    waves,
    when,
    ret,
    rv,
    membership,
    count,
    slow,
    fast,
    fiscal,
    momentum,
    own_industry,
    relation,
):
    n, m = membership.shape
    # 每只股票的潜在概念限于所有达到当日人数门槛的合格概念。
    size = np.zeros(n, np.int16)
    for j in range(n):
        for k in range(m):
            if membership[j, k] and count[k] >= 4:
                size[j] += 1
    keys = np.empty((n, 1 + int(size.max())), np.int16)
    for j in range(n):
        used = 0
        for k in range(m):
            if membership[j, k] and count[k] >= 4:
                keys[j, used] = k
                used += 1
    # 同伴数和合格标签数的乘积是明细数的上界，分批分配，避免按全市场展开。
    capacity = 0
    for i in range(len(cols)):
        w = locks[i]
        if w < 0:
            continue
        for h in waves[w]:
            if h < 0:
                break
            capacity += size[h]
    witness = np.empty((capacity, 6), np.float64)
    labels = np.empty((min(len(rows) * m, capacity), 19), np.float64)
    cursor = offset = 0
    temp = np.empty((m, waves.shape[1]), np.int32)
    rho = np.empty_like(temp, dtype=np.float64)
    number = np.zeros(m, np.int32)
    entered = np.zeros(m, np.int32)
    for ix in range(len(cols)):
        j = cols[ix]
        w = locks[ix]
        if w < 0:
            continue
        amount = 0
        for h in waves[w]:
            if h < 0:
                break
            if j == h or not valid[h] or bad[h] >= when[w] or size[h] == 0:
                continue
            value = priority.corr2(rv, t, j, h, 40)
            for a in range(size[h]):
                k = keys[h, a]
                if number[k] == 0:
                    entered[amount] = k
                    amount += 1
                temp[k, number[k]] = h
                rho[k, number[k]] = value
                number[k] += 1
        for a in range(amount):
            k = entered[a]
            total = number[k]
            number[k] = 0
            fit = (membership[j, k] & 2) != 0
            good = (membership[j, k] & 1) != 0
            if not good and not fit and (slow[j, k] < 0.15 or fast[j, k] < 0.15):
                continue
            supports = evidence = up = 0
            acc = 0.0
            first = second = -2.0
            for b in range(total):
                h = temp[k, b]
                nm = rho[k, b]
                if membership[h, k] & 1:
                    supports += 1
                    evidence += int(nm >= 0.35)
                acc += ret[h]
                up += int(ret[h] > 0)
                if nm > first:
                    second = first
                    first = nm
                elif nm > second:
                    second = nm
            clear = (
                second >= 0.35
                and age[ix] <= 60
                and (
                    fit or (evidence >= 2 and slow[j, k] >= 0.15 and fast[j, k] >= 0.15)
                )
            )
            if not good and not clear:
                continue
            part = rs = ri = np.nan
            sec = sector[ix]
            if sec >= 0:
                rs = float(own_industry[ix])
                ri = float(relation[sec, k])
                den = (1.0 - rs * rs) * (1.0 - ri * ri)
                if den > 1e-7 and abs(rs) < 1 and abs(ri) < 1:
                    part = max(-1.0, min(1.0, (slow[j, k] - rs * ri) / np.sqrt(den)))
            labels[cursor, 0] = rows[ix]
            labels[cursor, 1] = k
            labels[cursor, 2] = total
            labels[cursor, 3] = first
            labels[cursor, 4] = second
            labels[cursor, 5] = clear
            labels[cursor, 6] = fiscal[j, k]
            labels[cursor, 7] = 100 * acc / total
            labels[cursor, 8] = up / total
            labels[cursor, 9] = slow[j, k]
            labels[cursor, 10] = fast[j, k]
            labels[cursor, 11] = supports
            labels[cursor, 12] = evidence
            labels[cursor, 13] = good
            labels[cursor, 14] = fit
            labels[cursor, 15] = rs
            labels[cursor, 16] = ri
            labels[cursor, 17] = part
            labels[cursor, 18] = momentum[k]
            for b in range(total):
                h = temp[k, b]
                witness[offset, 0] = cursor
                witness[offset, 1] = h
                witness[offset, 2] = rho[k, b]
                witness[offset, 3] = fiscal[h, k]
                witness[offset, 4] = int((membership[h, k] & 2) != 0)
                witness[offset, 5] = ret[h]
                offset += 1
            cursor += 1
    return labels[:cursor].copy(), witness[:offset].copy()


def cross(z, q):
    p = order(z)
    ids = p[~z.row.iloc[p].duplicated().to_numpy()]
    top = z.loc[ids].set_index("row").sort_index()
    actual = q[q.k.ge(0)]
    require(
        len(top) == len(actual) and top.index.equals(actual.index), "合格概念范围不一致"
    )
    checks = {}
    for col in "k same rho1 rho2 clear proof same_ret same_up own60 own20 supports sources ranked viafit".split():
        err = float(np.abs(top[col].to_numpy() - actual[col].to_numpy()).max())
        checks[col] = err
        require(err <= 1e-5, "原首选概念或联动不一致 " + col)
    return checks


def compact(a, cols, strings, high):
    z = pd.DataFrame(a, columns=cols)
    for k in z.columns:
        if k in high:
            z[k] = z[k].astype("int32")
        elif k in strings:
            z[k] = z[k].astype("int16")
        elif k not in ("rho1", "rho2", "momentum", "rho"):
            z[k] = z[k].astype("float32")
    return z


def build(a, q):
    p = a.p
    reg = peers.registry(p, a.waves)
    rv = priority.residual(p)
    valid = p.available & p.bounded & np.isfinite(p.ret)
    book = lagged.Book(p)
    prices = a.levels[:, :323]
    index = a.levels[:, 323:-1]

    def excess(x):
        y = np.full_like(x, np.nan)
        y[1:] = (
            x[1:] / x[:-1] - p.market[1 : len(x), None] / p.market[: len(x) - 1, None]
        )
        return y

    rc, ic = excess(prices), excess(index)
    nodes = []
    pairs = []
    cursor = 0
    start = perf_counter()
    with threadpool_limits(1):
        for i, (t, f) in enumerate(q.groupby("t", sort=True)):
            j = f.j.to_numpy(np.int32)
            sec = a.group_class[t, j]
            fiscal = book.by_day(p.days[t])
            x = links.normalized(rv[t - 60 : t])
            y = links.normalized(rc[t - 60 : t])
            h = links.normalized(ic[t - 60 : t])
            own = np.sum(x[j] * h[sec.clip(min=0)], axis=1)
            own[~np.any(x[j], axis=1)] = np.nan
            relation = np.ascontiguousarray(h @ y.T)
            relation[~np.any(h, axis=1)] = np.nan
            relation[:, ~np.any(y, axis=1)] = np.nan
            slow = np.ascontiguousarray(x @ y.T)
            fast = np.ascontiguousarray(
                links.normalized(rv[t - 20 : t]) @ links.normalized(rc[t - 20 : t]).T
            )
            live = np.isfinite(prices[[t - 60, t - 6, t - 1, t]]).all(axis=0)
            eligible, counts = lagged.join(slow, fast, fiscal, live, valid[t])
            momentum = prices[t - 1] / prices[t - 6] - 1
            raw, edges = calculate(
                t,
                f.index.to_numpy(),
                j,
                f.wave.to_numpy(np.int32),
                f.age.to_numpy(np.int32),
                sec,
                valid[t],
                reg.invalid[t],
                reg.cols,
                reg.times,
                p.ret[t],
                rv,
                eligible,
                counts,
                slow,
                fast,
                fiscal,
                momentum,
                own,
                relation,
            )
            if len(raw):
                nodes.append(raw)
                edges[:, 0] += cursor
                pairs.append(edges)
                cursor += len(raw)
            if i % 100 == 0:
                print(
                    "links", i, t, cursor, round(perf_counter() - start, 2), flush=True
                )
    values = compact(
        np.concatenate(nodes),
        FIELDS,
        {"k", "same", "clear", "supports", "sources", "ranked", "viafit"},
        {"row", "proof"},
    )
    evidence = compact(
        np.concatenate(pairs), PEERS, {"firm", "fitted"}, {"link", "proof"}
    )
    values[["t", "j"]] = q.loc[values.row, ["t", "j"]].to_numpy()
    return values, evidence


def audit(z, e, q):
    require(
        z.index.equals(pd.RangeIndex(len(z))) and not z.duplicated(["row", "k"]).any(),
        "标签有重复",
    )
    require(
        np.array_equal(z.same, np.bincount(e.link))
        and not e.duplicated(["link", "firm"]).any(),
        "同伴计数有误",
    )
    require(not np.any(z.j.to_numpy()[e.link] == e.firm), "同伴包含自身")
    require(np.array_equal(z.ranked.eq(1), z.proof.mod(4).ge(2)), "主营或规模等级错误")
    require((e.fitted.eq(1) | e.proof.mod(4).ge(2)).all(), "无归属同伴")
    require(
        np.array_equal(
            np.bincount(e.link, weights=e.proof.mod(4).ge(2).to_numpy()), z.supports
        ),
        "直接业务同伴不足",
    )
    return cross(z, q)


def read(q):
    out = folder()
    meta = json.loads((out / "summary.json").read_bytes())
    require(meta["pool"] == digest(cohorts.root() / "options.parquet"), "个股候选有变")
    values = []
    for f in ("candidates.parquet", "witnesses.parquet"):
        require(meta["hash"][f] == digest(out / f), "概念文件变化")
        values.append(pd.read_parquet(out / f))
    audit(*values, q)
    return tuple(values)


def main():
    init()
    a = cohorts.augment(bg.sources("lagged"))
    q = cohorts.read(a)
    z, e = build(a, q)
    checks = audit(z, e, q)
    out = folder()
    table(out / "candidates.parquet", z)
    table(out / "witnesses.parquet", e)
    paths = ["candidates.parquet", "witnesses.parquet"]
    counts = z.groupby("row").size()
    state = dict(
        groups=len(z),
        peers=len(e),
        total=len(counts),
        multiple=int(counts.gt(1).sum()),
        peak=int(counts.max()),
        maxerr=checks,
        hash={p: digest(out / p) for p in paths},
        pool=digest(cohorts.root() / "options.parquet"),
    )
    dump(out / "summary.json", state)
    print(state, flush=True)


if __name__ == "__main__":
    main()
