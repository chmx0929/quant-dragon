"""全主板的价格群与细分概念。无行情形态、风格或市场门槛预筛。
同时计算不看后采成员表的纯价格映射。所有相关性在信号日前截断。
"""

import pickle
from time import perf_counter
import numpy as np
import pandas as pd
from numba import njit
from threadpoolctl import threadpool_limits
from ..settings import OUT, ROOT as PROJECT, START, END, require
from .. import receipts, peers
from . import priority, warmup
from .common import ROOT, init, table, dump, digest

DIR = ROOT / "features"
CHUNK = 40


def blocks(p):
    start = p.pos[START]
    stop = p.pos[END] + 1
    for t in range(start, stop, CHUNK):
        yield t, min(stop, t + CHUNK)


def static_members(p):
    src = np.load(OUT / "members.npy")
    names = pd.read_csv(OUT / "concepts.csv")
    vendors = pd.DataFrame(
        pickle.loads((PROJECT / "data/ths/ths_index.pkl").read_bytes())
    ).set_index("ts_code")
    release = names.code.map(vendors.list_date)
    require(
        src.shape == (323, len(p.codes)) and np.array_equal(names.k, np.arange(323)),
        "原业务概念数量、顺序不符",
    )
    close = np.load(OUT / "concept_close.npy")
    dates = np.array(p.days[: len(close)])
    require(
        release.notna().all()
        and not np.any(
            (dates[:, None] < release.to_numpy()[None, :]) & np.isfinite(close)
        ),
        "早于概念指数上市日",
    )
    table(
        DIR / "dates.csv",
        names[["k", "code", "name", "first", "last"]].assign(listed=release),
    )
    return src, close


def filing_matrix(p, src):
    # 稀疏边按股票、概念排序。每行只使用当时已披露的成员，先截止再计算名次。
    stocks, labels = np.nonzero(src.T)
    keys = np.full(src.shape, -1, np.int32)
    keys[labels, stocks] = np.arange(len(stocks))
    idx = np.r_[0, np.bincount(stocks, minlength=len(p.codes)).cumsum()].astype(
        np.int32
    )
    proof = pd.read_parquet(OUT / "financial_evidence.parquet").reset_index(drop=True)
    proof["id"] = np.arange(len(proof)) + 1
    proof["j"] = proof.code.map(p.col).fillna(-1).astype(int)
    proof["edge"] = np.where(proof.j >= 0, keys[proof.k, proof.j], -1)
    require((proof.loc[proof.j >= 0, "edge"] >= 0).all(), "财报证据不在成员表")
    N = p.pos[END] + 1
    days = np.array(p.days[:N])
    matrix = np.zeros((N, len(stocks)), np.int32)
    grid = pd.DataFrame(dict(day=days, period=[receipts.window(d) for d in days]))
    sales = proof.sort_values(["bz_sales", "code"], ascending=[False, True])
    for period, batch in grid[grid.day >= START].groupby("period"):
        q = sales[sales.period == period]
        require(len(q) > 0, "缺失共同财报期")
        breaks = np.unique(
            np.r_[
                batch.index.min(),
                [
                    x
                    for x in np.searchsorted(days, q.announced.unique(), side="right")
                    if batch.index.min() < x <= batch.index.max()
                ],
                batch.index.max() + 1,
            ]
        ).astype(int)
        for first, last in zip(breaks[:-1], breaks[1:], strict=True):
            day = p.days[first]
            x = q[q.announced < day].copy()
            g = x.groupby("k", sort=False)
            size = g["k"].transform("size")
            front = (size >= 5) & (g.cumcount() < np.minimum(3, (size + 9) // 10))
            tag = np.select([x.ratio >= 0.10, front], [3, 2], default=1)
            conflict = (
                (x.code == "603199.SH")
                & (x.period == "20230630")
                & x.bz_item.eq("索道缆车业务")
            )
            tag[conflict] = 1
            use = (x.edge >= 0).to_numpy()
            matrix[first:last, x.edge.to_numpy()[use]] = (
                x.id.to_numpy()[use] * 4 + tag[use]
            )
    table(DIR / "filings.parquet", proof)
    # 与原始逐日全宽表的独立排名法核对。
    ranks = pd.read_parquet(OUT / "financial_ranks.parquet")
    j = ranks.code.map(p.col).to_numpy(int)
    t = ranks.day.map(p.pos).to_numpy(int)
    v = matrix[t, keys[ranks.k, j]] % 4
    target = np.select([ranks.is_main, ranks.is_front], [3, 2], default=1)
    target[
        (ranks.code == "603199.SH")
        & (ranks.period == "20230630")
        & ranks.bz_item.eq("索道缆车业务")
    ] = 1
    require(np.array_equal(v, target), "逐日财报未对齐")
    return idx, labels.astype(np.int16), matrix


@njit(cache=True)
def link_map(cols, times, roles, last_bad, nbits):
    n, m = last_bad.shape
    wave = np.full((n, m), -1, np.int32)
    role = np.zeros((n, m), np.int16)
    for w in range(len(times)):
        s = times[w]
        for k in range(cols.shape[1]):
            j = cols[w, k]
            if j < 0:
                break
            mask = roles[w, k]
            for t in range(s + 1, min(n, s + 121)):
                if last_bad[t, j] >= s:
                    break
                prev = wave[t, j]
                if prev >= 0:
                    old = role[t, j]
                    if old != 0 and mask == 0:
                        continue
                    if (old != 0) == (mask != 0):
                        if times[prev] > s or (
                            times[prev] == s and nbits[old] >= nbits[mask]
                        ):
                            continue
                wave[t, j] = w
                role[t, j] = mask
    return wave, role


@njit(cache=True)
def normalized(z):
    n, m = z.shape
    val = np.zeros((m, n), np.float32)
    for j in range(m):
        total = 0.0
        count = 0
        d2 = 0.0
        for i in range(n):
            if np.isfinite(z[i, j]):
                total += z[i, j]
                count += 1
        if count != n:
            continue
        mean = total / count
        for i in range(n):
            a = z[i, j] - mean
            d2 += a * a
        if d2 <= 1e-16:
            continue
        for i in range(n):
            val[j, i] = (z[i, j] - mean) / np.sqrt(d2)
    return val


def infer(t, rv, concept, valid):
    # 先固定昨天的方向，再看今天的同伴响应。只按昨日以前的指数数据分配，毋须任何静态成分。
    a = normalized(rv[t - 60 : t])
    b = normalized(concept[t - 60 : t])
    rho = a @ b.T
    best = np.argmax(rho, axis=1)
    c60 = rho[np.arange(len(a)), best]
    c20 = (normalized(rv[t - 20 : t]) * normalized(concept[t - 20 : t])[best]).sum(
        axis=1
    )
    assigned = np.where(valid & (c60 >= 0.4) & (c20 >= 0.25), best, -1)
    return assigned, c60, c20


@njit(cache=True)
def peer_features(
    t,
    ids,
    valid,
    rv,
    raw,
    ws,
    roles,
    cols,
    times,
    mask,
    invalid,
    member,
    starts,
    labels,
    facts,
    levels,
    model,
    fast,
    slow,
):
    result = np.full((len(ids), 32), np.nan)
    kcount = levels.shape[1]
    total = np.zeros(kcount)
    positive = np.zeros(kcount)
    counts = np.zeros(kcount)
    fit_count = np.zeros(kcount)
    fit_up = np.zeros(kcount)
    fit_total = np.zeros(kcount)
    for j in range(valid.shape[1]):
        if not valid[t, j]:
            continue
        for m in range(starts[j], starts[j + 1]):
            k = labels[m]
            counts[k] += 1
            total[k] += raw[t, j]
            if raw[t, j] > 0:
                positive[k] += 1
        k = model[j]
        if k >= 0:
            fit_count[k] += 1
            fit_total[k] += raw[t, j]
            if raw[t, j] > 0:
                fit_up[k] += 1
    group = np.zeros(cols.shape[1], np.int32)
    scores = np.zeros(cols.shape[1])
    for i in range(len(ids)):
        j = ids[i]
        w = ws[t, j]
        r = roles[t, j]
        result[i, 0] = w
        result[i, 1] = r
        n = npos = flex = f_down = foll = s_down = 0
        gsum = fsum = ssum = 0.0
        age = -1
        if w >= 0:
            age = t - times[w]
            for h in range(cols.shape[1]):
                other = cols[w, h]
                if other < 0:
                    break
                if other == j or not valid[t, other] or invalid[t, other] >= times[w]:
                    continue
                a = raw[t, other]
                m = mask[w, h]
                gsum += a
                if a > 1e-10:
                    npos += 1
                if m & 4:
                    flex += 1
                    fsum += a
                    if a < -1e-10:
                        f_down += 1
                if m & 8:
                    foll += 1
                    ssum += a
                    if a < -1e-10:
                        s_down += 1
                group[n] = other
                scores[n] = priority.corr2(rv, t, j, other, 40)
                n += 1
        weak = (
            flex >= 2 and f_down >= 0.6 * flex and fsum <= (-0.01 + 1e-10) * flex
        ) or (foll >= 2 and s_down >= 0.6 * foll and ssum <= (-0.01 + 1e-10) * foll)
        strong = n >= 4 and npos >= 0.6 * n and gsum >= (0.01 - 1e-10) * n
        result[i, 2] = age
        result[i, 3] = n
        result[i, 4] = gsum / max(1, n) * 100
        result[i, 5] = npos / max(1, n)
        result[i, 6] = weak
        result[i, 7] = strong
        result[i, 8] = -1
        result[i, 18] = -1
        result[i, 19] = -1
        result[i, 26] = -1
        result[i, 30] = -1
        result[i, 31] = -1
        max_value = (-1, -1, -3.0, -1000.0, -10000)
        best_score = -1000.0
        for e in range(starts[j], starts[j + 1]):
            k = labels[e]
            if (
                counts[k] < 5
                or not np.isfinite(levels[t, k])
                or not np.isfinite(levels[t - 20, k])
            ):
                continue
            momentum = levels[t - 1, k] / levels[t - 6, k] - 1
            if not np.isfinite(momentum):
                continue
            if momentum > best_score:
                result[i, 18] = k
                best_score = momentum
            if n == 0:
                continue
            same = 0
            rho1 = rho2 = -2.0
            lead0 = lead1 = -1
            active = 0.0
            positive_peers = 0
            for m in range(n):
                other = group[m]
                if member[k, other]:
                    same += 1
                    active += raw[t, other]
                    if raw[t, other] > 1e-10:
                        positive_peers += 1
                    score = scores[m]
                    if score > rho1:
                        rho1, rho2 = score, rho1
                        lead0, lead1 = other, lead0
                    elif score > rho2:
                        rho2 = score
                        lead1 = other
            if same <= 0:
                continue
            clear = rho2 >= 0.35 and age <= 60
            financial = facts[t, e] % 4 >= 2
            if not clear and not financial:
                continue
            key = (int(clear), int(financial), rho2, momentum, -int(k))
            if key <= max_value:
                continue
            max_value = key
            result[i, 8] = k
            result[i, 9] = same
            result[i, 10] = rho1
            result[i, 11] = rho2
            result[i, 12] = clear
            result[i, 13] = facts[t, e]
            result[i, 14] = active / same * 100
            result[i, 15] = positive_peers / same
            result[i, 16] = (total[k] - raw[t, j]) / max(1, counts[k] - 1) * 100
            result[i, 17] = (positive[k] - int(raw[t, j] > 0)) / max(1, counts[k] - 1)
            result[i, 30] = lead0
            result[i, 31] = lead1
        k = model[j]
        if k >= 0 and np.isfinite(levels[t, k]) and fit_count[k] >= 4:
            result[i, 19] = k
            result[i, 20] = fit_count[k] - 1
            result[i, 21] = (fit_total[k] - raw[t, j]) / (fit_count[k] - 1) * 100
            result[i, 22] = (fit_up[k] - int(raw[t, j] > 0)) / (fit_count[k] - 1)
            result[i, 23] = slow[j]
            result[i, 24] = fast[j]
            result[i, 25] = int(k == result[i, 8])
        else:
            result[i, 25] = 0
        # 纯价格波段内的同概念交集，去掉财报门，用于消融。
        alt = (-1.0, -3.0, -1000.0, -10000)
        for e in range(starts[j], starts[j + 1]):
            k = labels[e]
            if (
                n == 0
                or counts[k] < 5
                or not np.isfinite(levels[t, k])
                or not np.isfinite(levels[t - 20, k])
            ):
                continue
            m5 = levels[t - 1, k] / levels[t - 6, k] - 1
            if not np.isfinite(m5):
                continue
            same = 0
            rho = -2.0
            active = 0.0
            for m in range(n):
                if member[k, group[m]]:
                    same += 1
                    rho = max(scores[m], rho)
                    active += raw[t, group[m]]
            if same == 0:
                continue
            key2 = (float(min(3, same)), rho, m5, -int(k))
            if key2 > alt:
                alt = key2
                result[i, 26] = k
                result[i, 27] = same
                result[i, 28] = rho
                result[i, 29] = active / same * 100
    return result


FIELDS = "wave role age ng group_ret group_up weak strong k same rho1 rho2 clear proof same_ret same_up peer_ret peer_up plain dyn dyn_n dyn_ret dyn_up rho60 rho20 agree group_k group_same group_corr group_peer witness1 witness2".split()
INTS = "wave role age ng weak strong k same clear proof plain dyn dyn_n agree group_k group_same witness1 witness2".split()


def process(p, base):
    start = perf_counter()
    member, prices = static_members(p)
    idx, ks, proof = filing_matrix(p, member)
    print("financial", len(ks), round(perf_counter() - start, 1), flush=True)
    rv = priority.residual(p)
    reg = peers.registry(p, base)
    ws, role = link_map(
        reg.cols,
        reg.times,
        reg.mask,
        reg.invalid,
        np.array([k.bit_count() for k in range(16)]),
    )
    require(
        not np.any((ws >= 0) & (reg.times[ws] >= np.arange(len(p.days))[:, None])),
        "当日或未来角色",
    )
    market = p.market[: len(prices)]
    cr = np.full_like(prices, np.nan)
    cr[1:] = prices[1:] / prices[:-1] - market[1:, None] / market[:-1, None]
    valid = p.available & p.bounded & np.isfinite(p.ret)
    chunks = []
    for start_t, end_t in blocks(p):
        path = DIR / f"links_{start_t}.parquet"
        pieces = []
        for t in range(start_t, end_t):
            ids = np.flatnonzero(valid[t])
            dyn, r60, r20 = infer(t, rv, cr, valid[t])
            data = peer_features(
                t,
                ids,
                valid,
                rv,
                p.ret,
                ws,
                role,
                reg.cols,
                reg.times,
                reg.mask,
                reg.invalid,
                member,
                idx,
                ks,
                proof,
                prices,
                dyn,
                r20,
                r60,
            )
            z = pd.DataFrame(data.astype("float32"), columns=FIELDS)
            z.insert(0, "j", ids.astype("int16"))
            z.insert(0, "t", np.int16(t))
            pieces.append(z)
        df = pd.concat(pieces, ignore_index=True)
        for col in INTS:
            df[col] = df[col].fillna(-1).astype("int32" if col == "proof" else "int16")
        require(
            df[
                (df.k >= 0)
                & (
                    (df.age <= 0)
                    | (df.same < 1)
                    | ((df.clear != 1) & (df.proof % 4 < 2))
                )
            ].empty,
            "股日同群凭证出错",
        )
        table(path, df)
        chunks.append(
            dict(
                t=start_t,
                end=end_t - 1,
                file=path.name,
                sha256=digest(path),
                n=len(df),
                p=int((df.k >= 0).sum()),
                dyn=int((df.dyn >= 0).sum()),
                both=int((df.agree > 0).sum()),
            )
        )
        print(
            start_t,
            end_t,
            len(df),
            chunks[-1]["p"],
            chunks[-1]["dyn"],
            round(perf_counter() - start, 1),
            flush=True,
        )
    table(DIR / "links.csv", pd.DataFrame(chunks))
    dump(
        DIR / "summary.json",
        {k: sum(r[k] for r in chunks) for k in ("n", "p", "dyn", "both")},
    )


def main():
    init()
    p, w = peers.load_panel()
    warmup.apply(p)
    with threadpool_limits(limits=1, user_api="blas"):
        process(p, w)


if __name__ == "__main__":
    main()
