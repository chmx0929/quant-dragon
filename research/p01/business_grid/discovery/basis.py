"""直接将原始收盘、开盘、复权、总市值和概念指数逐日还原为四种买点。"""

from decimal import Decimal

import argparse
from time import perf_counter
from types import SimpleNamespace
import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from . import (
    blend_grid as bg,
    earnings,
    independent,
    lagged,
    link_check as lc,
    links,
    manual,
    panel,
    vicinity as v,
    gross,
)
from .common import init, dump, table, digest
from ..settings import require, OUT


def capitalization(a):
    from online.p01.roles_market import capitalizations

    p = a.p
    path = gross.DIR / "raw_signals" / "total_mv.npy"
    if path.exists():
        return np.load(path, mmap_mode="r")
    # 与逐日总市值对照，排除将原始行情文件中流通市值误读为总市值的情形。
    data = capitalizations(p, p.days[a.begin : a.stop])
    amount = np.full((a.stop, len(p.codes)), np.nan, np.float32)
    for t, day in enumerate(p.days[a.begin : a.stop], a.begin):
        amount[t] = [data[day].get(c, np.nan) for c in p.codes]
    path.parent.mkdir(parents=True, exist_ok=True)
    np.save(path, amount)
    return amount


def quotes(a):
    cap = capitalization(a)
    with np.load(manual.PRICE) as d:
        require(
            np.array_equal(d["codes"], a.p.codes)
            and np.array_equal(d["days"], a.p.days),
            "行情快照错位",
        )
        z = SimpleNamespace(
            **{
                c: d[c]
                for c in (
                    "open",
                    "close",
                    "high",
                    "low",
                    "factor",
                    "circ_mv",
                    "amount",
                    "pct_chg",
                    "pre_close",
                )
            }
        )
    z.prices = z.close * z.factor
    z.bottom = z.low * z.factor
    z.theme = np.load(OUT / "concept_close.npy", mmap_mode="r")
    require(
        np.allclose(z.prices[: a.stop], a.p.adj[: a.stop], equal_nan=True), "复权价错位"
    )
    z.total_mv = cap
    return z


def rebuilt(q, z):
    t = z.t.to_numpy(int)
    j = z.j.to_numpy(int)
    k = z.theme.to_numpy(int)
    current = q.prices[t, j]

    def average(w=10, lag=0):
        h = t[:, None] - np.arange(lag + 1, lag + w + 1)
        return np.mean(q.prices[h, j[:, None]], axis=1)

    dist = q.high[t, j] - q.low[t, j]
    rec = dict(
        price=q.close[t, j],
        amount=q.amount[t, j] / 1e5,
        mv=q.total_mv[t, j],
        r1=q.pct_chg[t, j],
        body=(q.close[t, j] / q.open[t, j] - 1) * 100,
        lower=(np.minimum(q.open[t, j], q.close[t, j]) - q.low[t, j])
        / q.pre_close[t, j]
        * 100,
        location=np.divide(
            q.close[t, j] - q.low[t, j], dist, where=dist > 0, out=np.full(len(t), 0.5)
        ),
        before10=(q.prices[t - 1, j] / average(lag=1) - 1) * 100,
        ma10=(current / average() - 1) * 100,
        touch10=(q.bottom[t, j] / average() - 1) * 100,
        up5=(q.pct_chg[t[:, None] - np.arange(1, 6), j[:, None]] > 0).sum(axis=1),
    )
    low = q.bottom[t[:, None] - np.arange(1, 21), j[:, None]].min(axis=1)
    rec["low20"] = (current / low - 1) * 100
    for d in (3, 5, 10, 20):
        rec["r" + str(d)] = (current / q.prices[t - d, j] - 1) * 100
    for d in (1, 5, 20):
        rec["c_r" + str(d)] = (q.theme[t, k] / q.theme[t - d, k] - 1) * 100
    base = q.theme[t[:, None] - np.arange(1, 21), k[:, None]].mean(axis=1)
    rec["c_ma20"] = (q.theme[t, k] / base - 1) * 100
    for key, lag, src in (
        ("ma10", 0, q.close),
        ("before10", 1, q.close),
        ("touch10", 0, q.low),
    ):
        near = np.flatnonzero(np.abs(rec[key]) < 1e-8)
        for i in near:
            d = int(t[i] - lag)
            col = j[i]
            den = sum(
                Decimal(str(q.close[s, col])) * Decimal(str(q.factor[s, col]))
                for s in range(d - 10, d)
            )
            val = Decimal(str(src[d, col])) * Decimal(str(q.factor[d, col]))
            rec[key][i] = float((val * 10 - den) * 100 / den)
    out = pd.DataFrame(rec, index=z.index, dtype=np.float32)
    for name in ("companions", "participation", "weak", "strong", "clear", "verified"):
        out[name] = z[name]
    return out


def first(x, z, k, agree):
    def col(name, low=-1e6, high=1e6):
        return x[name].fillna(0.0).to_numpy(float).clip(low, high)

    stock = (x.amount >= 1) & (x.price >= 3) & (x.r1 < 9.8)
    small = (x.amount >= 0.70) & (x.price > 2) & (x.mv <= 800) & (x.weak == 0)
    group = (x.companions > 0) & (x.participation >= 0.5)
    c5 = col("c_r5", -12, 12)
    c20 = col("c_r20", -30, 30)
    r1 = col("r1", -10, 10)
    r5 = col("r5", -15, 15)
    peers = col("companions", -6, 6)
    location = col("location", 0, 1)
    strength = col("strong") - col("weak")
    if k in (14, 30):
        condition = (
            ((x.before10 <= 0) & (x.ma10 > 0) & (x.r1 > 3.5) & (x.location > 0.42))
            if k == 14
            else (
                (x.lower >= 2.6)
                & (x.location >= 0.79)
                & (x.touch10 <= 0)
                & (x.r1 > -4.7)
            )
        )
        ok = condition & group & stock
        score = (c5 + 0.2 * c20) - 0.7 * r1 + 0.2 * r5 + 3 * strength
    elif k == 259:
        ok = (
            (x.r10 - x.r1 < -8)
            & (x.r1 > 0)
            & (x.body >= 0)
            & (x.location > 0.55)
            & small
            & (x.c_r5 >= 3)
            & (x.c_ma20 > 0)
            & agree
        )
        score = r1 + 0.25 * r5 + 2 * location + strength + 0.7 * peers
    elif k == 567:
        ok = (
            (x.r20 > 5)
            & (x.r1 > 2)
            & (x.r3 > 0)
            & (x.location > 0.55)
            & (x.up5 >= 2)
            & small
            & (x.c_r1 < 0)
            & (x.c_r20 > 0)
            & x.verified.eq(1)
        )
        score = -col("low20", 0, 25) + 3 * location + col("lower", 0, 4) + peers
    else:
        raise ValueError(k)
    use = z.loc[ok, ["t", "j", "theme"]].copy()
    use["rank"] = score[ok].astype(np.float32)
    return use.sort_values(
        ["t", "rank", "j"], ascending=[True, False, True]
    ).drop_duplicates("t")


def recompute(a):
    q = quotes(a)
    folder = gross.DIR / "raw_signals"
    selection = []
    audit = []
    n = 0
    with lagged.alternate(a):
        for first_day, end in links.blocks(a.p):
            base = panel.block(a, first_day, check=True)
            z = panel.aligned(a, base, "priority")
            own = base.loc[z.index]
            x = rebuilt(q, z)
            for key in x:
                diff = np.abs(x[key] - z[key])
                bad = ~np.isclose(
                    x[key].to_numpy(),
                    z[key].to_numpy(),
                    rtol=1.5e-6,
                    atol=1.0e-5,
                    equal_nan=True,
                )
                if bad.any():
                    u = np.flatnonzero(bad)[0]
                    print(
                        "mismatch",
                        key,
                        int(z.t.iat[u]),
                        int(z.j.iat[u]),
                        x[key].iat[u],
                        z[key].iat[u],
                        int(bad.sum()),
                        flush=True,
                    )
                audit.append(
                    dict(
                        t=first_day,
                        key=key,
                        wrong=int(bad.sum()),
                        n=len(z),
                        max_abs=diff.max(),
                    )
                )
            for k in v.AT:
                picks = first(x, z, k, own.agree.eq(1))
                use = own.loc[picks.index]
                got = np.full(end - first_day, -1, np.int16)
                got[picks.t.to_numpy() - first_day] = picks.j
                saved = np.load(v.path(False) / f"orders_{k}.npy", mmap_mode="r")[
                    v.MID, first_day - a.begin : end - a.begin
                ]
                delta = np.flatnonzero(got != saved)
                if len(delta):
                    print(
                        "lead changed",
                        k,
                        first_day + delta[:8],
                        got[delta[:8]],
                        saved[delta[:8]],
                        flush=True,
                    )
                audit.append(
                    dict(
                        t=first_day,
                        key="entry" + str(k),
                        wrong=len(delta),
                        n=end - first_day,
                        max_abs=0.0,
                    )
                )
                selection.append(
                    use[
                        [
                            "t",
                            "j",
                            "k",
                            "wave",
                            "role",
                            "clear",
                            "ranked",
                            "weak",
                            "strong",
                            "same",
                            "same_ret",
                            "same_up",
                            "supports",
                            "sources",
                        ]
                    ].assign(expert=k)
                )
            n += len(z)
    labels = pd.concat(selection, ignore_index=True)
    check = pd.DataFrame(audit)
    table(folder / "rebuild.csv", check)
    table(folder / "candidates.parquet", labels)
    print("raw selection", n, len(labels), check.wrong.sum(), flush=True)
    require(check.wrong.sum() == 0, "逐股价格、财报或排序与首选不一致")
    return labels


def verify(a, src):
    start = perf_counter()
    p = a.p
    quotes = np.load(OUT / "concept_close.npy")
    raw = np.full_like(p.mark, np.nan)
    raw[1:] = p.mark[1:] / p.mark[:-1] - 1
    market = np.r_[0.0, p.market[1:] / p.market[:-1] - 1]
    valid = p.available & p.bounded & np.isfinite(p.ret)
    stocks = np.where(valid, raw - market[:, None], np.nan)
    themes = np.full_like(quotes, np.nan)
    themes[1:] = np.diff(quotes, axis=0) / quotes[:-1] - market[1 : len(quotes), None]
    ledger = pd.read_parquet(earnings.DIR / "receipts.parquet")
    peer = independent.Peer(p, a.waves)
    report = []
    for i, (t, keys) in enumerate(src.drop_duplicates(["t", "j", "k"]).groupby("t")):
        day = p.days[t]
        active, period = lc.current_ledger(ledger, day, p.col)
        live = np.isfinite(quotes[[t, t - 1, t - 6, t - 60]]).all(axis=0)

        def matrix(w):
            return lc.normalized(stocks[t - w : t]).T @ lc.normalized(themes[t - w : t])

        slow, fast = matrix(60), matrix(20)
        price, finance = lc.group(slow, fast, active, live, valid[t])
        for row in keys.itertuples():
            j, k = row.j, row.k
            w, role = peer.lock(t, j)
            require(w == row.wave and role == row.role and w >= 0, "候选同群时间异常")
            wave = a.waves[w]
            strong, weak, *_ = peer.status(t, j, w)
            require(strong == row.strong and weak == row.weak, "同伴强弱不符")
            same = [
                h
                for h in wave.members
                if j != h
                and (price[h, k] or finance[h, k])
                and p.suitable[wave.confirmed : t + 1, h].all()
            ]
            require(len(same) == row.same and len(same) > 0, "同类股票数量变化")
            members = raw[t, same]
            avg = 100 * sum(members) / len(same)
            count = np.sum(members > 0)
            require(
                np.isclose(avg, row.same_ret, atol=1e-5)
                and np.isclose(count / len(same), row.same_up, atol=1e-6),
                "同伴收益不符",
            )
            require(not a.risk.all[t, j] and valid[t, j], "风险或交易条件不符")
            source = sum(finance[h, k] for h in same)
            require(
                source == row.supports and finance[j, k] == bool(row.ranked),
                "财报支撑不符",
            )
            report.append(
                dict(
                    day=day,
                    code=p.codes[j],
                    k=k,
                    confirmed=p.days[wave.confirmed],
                    prior=p.days[t - 1],
                    same=len(same),
                    financial=int(source),
                    return_mean=avg,
                    green=int(count),
                    strong=strong,
                    weak=weak,
                )
            )
        if i % 250 == 0:
            print(
                "audit",
                day,
                i,
                len(report),
                round(perf_counter() - start, 1),
                flush=True,
            )
    folder = gross.DIR / "raw_signals"
    table(folder / "peer_check.parquet", pd.DataFrame(report))
    dump(
        folder / "proof.json",
        dict(
            rows=len(report),
            entry=digest(folder / "candidates.parquet"),
            peer=digest(folder / "peer_check.parquet"),
            basis=digest(folder / "rebuild.csv"),
        ),
    )
    print("audited", len(report), flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--skip-entry", action="store_true")
    opt = parser.parse_args()
    init()
    with bg.active("lagged"), threadpool_limits(1):
        a = panel.assets()
        independent.input_series(a.p)
        if opt.skip_entry:
            labels = pd.read_parquet(gross.DIR / "raw_signals/candidates.parquet")
        else:
            labels = recompute(a)
        verify(a, labels)


if __name__ == "__main__":
    main()
