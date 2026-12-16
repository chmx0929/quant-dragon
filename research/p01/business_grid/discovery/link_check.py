"""以独立双精度算法复查同群和当时可见的财报排名。保存每条实际证据链。"""

import argparse
from time import perf_counter
import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits
from ..settings import OUT, require
from . import panel, independent, gross, earnings, lagged
from .common import init, table, dump, digest

DIR = gross.DIR / "proof"
KEY = ["t", "j", "k"]


def normalized(a):
    x = a - a.mean(axis=0)
    scales = np.sqrt(np.sum(x * x, axis=0))
    valid = (scales > 1e-8) & np.isfinite(scales)
    result = np.zeros_like(a, dtype=np.float64)
    result[:, valid] = x[:, valid] / scales[valid]
    return result


def pair(a, b):
    mask = np.isfinite(a) & np.isfinite(b)
    if mask.sum() < 32:
        return -2.0
    x = a[mask] - a[mask].mean()
    y = b[mask] - b[mask].mean()
    scale = np.linalg.norm(x) * np.linalg.norm(y)
    if scale * mask.sum() <= 1.0e-10:
        return -2.0
    return float(x @ y / scale)


def current_ledger(frame, date, col):
    y = int(date[:4])
    md = int(date[4:])
    period = (
        f"{y - 1}0630" if md < 501 else (f"{y - 1}1231" if md < 901 else f"{y}0630")
    )
    data = frame[
        frame.period.eq(period) & frame.valid & frame.announced.lt(date)
    ].copy()
    require(data["actual_date"].lt(date).all(), "财报实际公开日晚于信号日")
    order = data.sort_values(["bz_sales", "code"], ascending=[False, True])
    groups = order.groupby("k")
    order["rank"] = groups.cumcount() + 1
    order["peers"] = groups.id.transform("size")
    order["main"] = order.ratio.ge(0.10)
    order["top"] = (
        order.peers.ge(5)
        & order["rank"].le(3)
        & ((order["rank"] - 1) * 10 < order.peers)
    )
    order["j"] = order.code.map(col)
    order = order.dropna(subset=["j"]).copy()
    order["j"] = order.j.astype(int)
    require(not order.duplicated(["j", "k"]).any(), "同一股日财报重复")
    return order.set_index(["j", "k"]), period


def group(c60, c20, ledger, live, valid):
    # 与生产的逐个插入排名分开。只对达到双阈值的股票使用 NumPy 的稳定排序。
    strength = np.where((c20 >= 0.25) & (c60 >= 0.40) & live[None, :], c60, -1)
    top = np.argsort(-strength, axis=1, kind="stable")[:, :3]
    row = np.arange(len(valid))[:, None]
    values = strength[row, top]
    price = np.zeros_like(c60, bool)
    price[row, top] = (values >= values[:, 0:1] - 0.10) & (values >= 0.40)
    business = np.zeros_like(price)
    good = ledger[ledger.main | ledger.top]
    if len(good):
        j, k = good.index.to_frame(index=False).to_numpy(int).T
        business[j, k] = True
    enabled = valid[:, None] & live[None, :]
    return price & enabled, business & enabled


def targets(kinds, modes, source):
    rows = []
    for kind in kinds:
        for mode in modes:
            path = gross.DIR / "sweeps/all" / kind / mode
            for f in source:
                if not (path / f).exists():
                    continue
                x = pd.read_parquet(path / f)
                x = x[x.entry.ne("") & x.k.ge(0)]
                rows.append(
                    x[
                        [
                            *KEY,
                            "signal",
                            "entry",
                            "code",
                            "concept",
                            "wave",
                            "verified",
                            "clear",
                            "objective",
                        ]
                    ].assign(kind=kind, mode=mode, file=f)
                )
    require(len(rows) > 0, "没有已完成的时点规则可审核")
    return pd.concat(rows, ignore_index=True)


def collect(only):
    seq = []
    for info in pd.read_csv(lagged.DIR / "chunks.csv").itertuples():
        f = lagged.DIR / f"attribution_{info.first}.parquet"
        require(digest(f) == info.sha256, "归属表变化")
        subset = only[only.t.between(info.first, info.last)]
        if len(subset):
            v = pd.read_parquet(f)
            seq.append(subset.merge(v, on=KEY, how="inner", validate="one_to_one"))
    return pd.concat(seq, ignore_index=True)


def records(a, src):
    p = a.p
    market = np.r_[0.0, np.diff(p.market) / p.market[:-1]]
    prices = np.load(OUT / "concept_close.npy")
    stocks = np.where(p.available & p.bounded, p.ret - market[:, None], np.nan)
    themes = np.full_like(prices, np.nan)
    themes[1:] = np.diff(prices, axis=0) / prices[:-1] - market[1 : len(prices), None]
    valid = p.available & p.bounded & np.isfinite(p.ret)
    peer = independent.Peer(p, a.waves)
    facts = pd.read_parquet(earnings.DIR / "receipts.parquet")
    out = []
    first = perf_counter()
    require(len(src) > 0, "无交易")
    for i, (t, q) in enumerate(src.groupby("t")):
        day = p.days[t]
        ledger, period = current_ledger(facts, day, p.col)
        live = np.isfinite(prices[[t - 60, t - 6, t - 1, t]]).all(axis=0)

        def matrix(n):
            return normalized(stocks[t - n : t]).T @ normalized(themes[t - n : t])

        slow = matrix(60)
        fast = matrix(20)
        price, business = group(slow, fast, ledger, live, valid[t])
        for r in q.itertuples():
            j, k = r.j, r.k
            code = p.codes[j]
            w, role = peer.lock(t, j)
            require(w == r.wave and w >= 0 and role == r.role, "行情群锁定不符")
            wave = a.waves[w]
            age = t - wave.confirmed
            require(0 < age <= 120 and age == r.age, "行情群时点不符")
            candidates = [
                h
                for h in wave.members
                if h != j
                and valid[t, h]
                and (price[h, k] or business[h, k])
                and p.suitable[wave.confirmed : t + 1, h].all()
            ]
            proof = [h for h in candidates if business[h, k]]
            cor = {
                h: pair(stocks[t - 40 : t, j], stocks[t - 40 : t, h])
                for h in candidates
            }
            ranked = sorted(candidates, key=cor.get, reverse=True)
            sources = [h for h in proof if cor[h] >= 0.35]
            require(
                len(ranked) > 0
                and len(ranked) == r.same
                and len(proof) == r.supports
                and len(sources) == r.sources,
                f"同伴缺失 {day} {code} {k}",
            )
            rho1 = cor[ranked[0]]
            rho2 = cor[ranked[1]] if len(ranked) > 1 else -2.0
            require(
                abs(rho1 - r.rho1) < 1e-5 and abs(rho2 - r.rho2) < 1e-5,
                "见证同伴相关系数不符",
            )
            require(
                abs(fast[j, k] - r.own20) < 1e-5 and abs(slow[j, k] - r.own60) < 1e-5,
                "公司和概念的历史相关系数不符",
            )
            clear = (
                age <= 60
                and rho2 >= 0.35
                and (
                    price[j, k]
                    or (len(sources) >= 2 and fast[j, k] >= 0.15 and slow[j, k] >= 0.15)
                )
            )
            require(
                clear == r.clear
                and business[j, k] == r.ranked
                and price[j, k] == r.viafit
                and (clear or business[j, k]),
                "没有达到归属标准",
            )
            require(
                live[k] and ((business | price)[:, k]).sum() >= 4,
                "当日指数或同类股不够",
            )
            record = dict(
                announced="",
                item="",
                ratio=np.nan,
                amount=np.nan,
                sales_rank=0,
                comparables=0,
                grade="无分项",
            )
            if (j, k) in ledger.index:
                item = ledger.loc[j, k]
                require(r.proof // 4 == item.id, "收入分项错配")
                record.update(
                    announced=item.announced,
                    item=item.bz_item,
                    ratio=item.ratio,
                    amount=item.bz_sales,
                    sales_rank=item["rank"],
                    comparables=item.peers,
                    grade="主营分项"
                    if item.main
                    else "概念内规模"
                    if item.top
                    else "较小分项",
                )
            else:
                require(r.proof == 0, "无分项但携带收入信息")
            out.append(
                dict(
                    t=t,
                    j=j,
                    k=k,
                    signal=day,
                    code=code,
                    period=period,
                    confirmed=p.days[wave.confirmed],
                    age=age,
                    peer_count=len(ranked),
                    peer1=p.codes[ranked[0]],
                    rho1=rho1,
                    peer2=p.codes[ranked[1]] if len(ranked) > 1 else "",
                    rho2=rho2,
                    last_input=p.days[t - 1],
                    c20=fast[j, k],
                    c60=slow[j, k],
                    index_fit=bool(price[j, k]),
                    linked_firms=len(proof),
                    witnessed="、".join(p.codes[h] for h in proof),
                    anchor_count=len(sources),
                    override=not business[j, k],
                    verified=bool(business[j, k]),
                    clear=bool(clear),
                    **record,
                )
            )
        if i % 150 == 0:
            print(i, len(out), len(src), round(perf_counter() - first, 2), flush=True)
    return pd.DataFrame(out)


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--kinds", nargs="+", default=["lagged", "mix"])
    cli.add_argument(
        "--modes", nargs="+", default=["priority", "agree", "clear", "backed"]
    )
    cli.add_argument("--label", default="all")
    cli.add_argument("--files", nargs="+", default=["orders.parquet", "fills.parquet"])
    opt = cli.parse_args()
    init()
    a = panel.assets()
    path = DIR / opt.label
    x = targets(opt.kinds, opt.modes, opt.files)
    base = x[KEY].drop_duplicates()
    src = collect(base)
    require(len(src) == len(base), "信号找不到唯一对应的历史归属")
    with threadpool_limits(1):
        z = records(a, src)
    y = x.merge(
        z, on=[*KEY, "code", "signal", "verified", "clear"], validate="many_to_one"
    )
    require(len(y) == len(x) and (y.last_input < y.signal).all(), "同群结果或日期错位")
    require(
        y[y["mode"] == "agree"].linked_firms.gt(0).all()
        and y[y["mode"] == "backed"].verified.all()
        and y[y["mode"] == "clear"].clear.all(),
        "分组依据异常",
    )
    require(not a.risk.all[y.t, y.j].any(), "风险股入选")
    y["stricter"] = a.risk.conservative[y.t, y.j]
    y["updated"] = a.risk.repaired[y.t, y.j]
    y["next_exclusion"] = a.risk.conservative[y.t + 1, y.j]
    table(path / "proof.parquet", y)
    table(path / "ledger.csv", z)
    summary = (
        y.groupby(["kind", "mode", "file", "objective"])
        .agg(
            trades=("code", "size"),
            verified=("verified", "sum"),
            overrides=("override", "sum"),
            clear=("clear", "sum"),
            earlier=("stricter", "sum"),
            repaired=("updated", "sum"),
            entry_day=("next_exclusion", "sum"),
        )
        .reset_index()
    )
    table(path / "coverage.csv", summary)
    proof = dict(
        rows=len(x),
        individual=len(z),
        overrides=int(z.override.sum()),
        direct=int(z.verified.sum()),
        last_input_mismatch=int((z.last_input >= z.signal).sum()),
        sha256=digest(path / "proof.parquet"),
    )
    dump(path / "checked.json", proof)
    print(proof, flush=True)


if __name__ == "__main__":
    main()
