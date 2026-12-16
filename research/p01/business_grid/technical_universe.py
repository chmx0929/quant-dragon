"""独立取主板全体日线，避免用已经筛过突破涨幅和双市场门的样本测试其他形态。"""

import argparse
from hashlib import sha256
from unittest.mock import patch

import numpy as np
import pandas as pd

from engine.v7_universe import stock_name
from online.p01.roles_market import Market
from online.p01.roles_pick import above, setup
from research.p01 import verify_online as ref

from . import capture, events, fin_universe, peers, receipts, relevance, themes
from .settings import END, OUT, START, check, csv, require, save

DIR = OUT / "technical"
QUANTILES = (90, 93, 95, 97)


def wider(p, market):
    """成交额单位千元，市值单位亿元。MA 与突破位均使用信号日前的价格。"""
    with np.load(ref.PRICE, allow_pickle=False) as price:
        for field in ("close", "open", "factor", "amount"):
            require(
                np.allclose(price[field], getattr(p, field), equal_nan=True),
                "价格面板变更 " + field,
            )
        low = price["low"] * p.factor
    require(not (low > p.adj + 1e-9).any(), "最低价高于收盘")
    picks, prices, ids = [], [], {}
    for t in range(p.pos[START], p.pos[END] + 1):
        day = p.days[t]
        f = market.features(day)
        ctx = f["sector"]
        ready = f["count"] >= 30 and f["score"] >= 30
        double = f["count"] >= 50 and f["score"] >= 40
        # 关闭市场门限只适用于 B01 至 B03，前沿参数与其他形态各有独立门限。
        ok = (
            p.available[t]
            & np.isfinite(p.pct[t])
            & (p.amount[t] >= (75000 if ready else 100000))
        )
        if not double:
            ok &= p.pct[t] > 5.5
        panel = p.adj[t - 60 : t]
        m5, m20, m28, m60 = (panel[-n:].mean(axis=0) for n in (5, 20, 28, 60))
        ok &= (m5 > m20) & (m20 > m60) & (p.adj[t] > m28)
        # 成交额达标主板股票分位。先计算分位，再施加上市时长、选股池和形态门。
        price_day = p.pct[
            t,
            (p.amount[t] >= 100000) & np.isfinite(p.pct[t]) & np.isfinite(p.amount[t]),
        ]
        quantiles = (
            np.percentile(price_day, QUANTILES)
            if len(price_day) >= 200
            else [np.nan] * 4
        )
        limits = dict(zip((f"q{n}" for n in QUANTILES), quantiles, strict=True))
        sectors = {}
        for j in np.flatnonzero(ok):
            code = p.codes[j]
            mv = f["mv"].get(code)
            if not mv or not 0 < mv <= 800:
                continue
            z = panel[:, j]
            a, ret = p.amount[t - 20 : t, j], p.pct[t - 20 : t, j]
            amt, px = p.amount[t, j], p.adj[t, j]
            avg = a[-5:].mean()
            if not (
                np.isfinite(z).all()
                and above(z[-5:].mean(), z[-20:].mean())
                and above(z[-20:].mean(), z.mean())
                and above(px, z[-28:].mean())
                and np.isfinite(avg)
                and avg > 0
                and a[ret > 0].sum() >= a[ret < 0].sum()
            ):
                continue
            cross = above(px, z[-7:].mean()) and not above(z[-1], z[-8:-1].mean())
            if not double and not (cross and amt > 1.1 * avg):
                continue
            name = ctx["industries"].get(code)
            if name not in sectors:
                sectors[name] = market.sectors.signal(ctx, name, f["bull"])
            s = sectors[name]
            gain = strength = np.nan
            sid = -1
            if s:
                key = (name, s["sector_etf_code"])
                if key not in ids:
                    ids[key] = len(prices)
                    q = (
                        market.sectors.fine[name]
                        if key[1] is None
                        else market.sectors.funds[key[1]][1]
                    )
                    prices.append(q[0])
                sid = ids[key]
                ref_price = p.adj[s["low"], j]
                if np.isfinite(ref_price) and ref_price > 0:
                    gain = float(px / ref_price - 1)
                strength = s["strength"]
            rising = len(set(f["members"].get(code, [])) & f["bullish"])
            online = bool(gain >= 0 and (not f["bull"] or rising))
            picks.append(
                dict(
                    t=t,
                    j=j,
                    day=day,
                    code=code,
                    name=stock_name(p.master, code, day),
                    score=f["score"],
                    count=f["count"],
                    bull=f["bull"],
                    mv=mv,
                    pct=p.pct[t, j],
                    amount=amt / 1e5,
                    volume=amt / avg,
                    align=1,
                    cross=int(cross),
                    setup=setup(z, px, a, ret, amt),
                    online=online,
                    sector=name,
                    sid=sid,
                    ogain=gain,
                    ostrength=strength,
                    orising=rising,
                    px=px,
                    lo=low[t, j],
                    ma7=z[-7:].mean(),
                    ma28=z[-28:].mean(),
                    high20=z[-20:].max(),
                    high60=z.max(),
                    amt_now=amt,
                    amt_avg=avg,
                    **limits,
                )
            )
        if t % 200 == 0:
            print("technical", day, len(picks), flush=True)
    df = pd.DataFrame(picks)
    require(
        not df.duplicated(["t", "j"]).any() and df.t.is_monotonic_increasing,
        "未按日取唯一信号",
    )
    np.save(DIR / "industry_close.npy", np.asarray(prices))
    df.to_parquet(DIR / "before_tail.parquet", index=False)
    return df


def tails(df):
    # 复用捕获逻辑，仅拦截本次进程的相对写入位置，禁止覆盖主网格输入。
    with patch.multiple(capture, OUT=DIR, csv=lambda n, d: csv("technical/" + n, d)):
        capture.tails(df)


def repair(p):
    """只补缺失的整日分钟快照。留存原始缺项，收盘或分钟时间不符则拒绝合并。"""
    from . import disclosures

    path = DIR / "universe.parquet"
    store = DIR / "minute_patches"
    store.mkdir(exist_ok=True)
    df = pd.read_parquet(path)
    missing = pd.read_csv(DIR / "missing_tail.csv", dtype={"day": str})
    api = None
    items = []
    for row in missing.itertuples():
        day, code = row.day, row.code
        date = pd.Timestamp(day).strftime("%Y-%m-%d")
        file = store / f"{code}_{day}.parquet"
        if not file.exists():
            if api is None:
                api = disclosures.client()
            source = api.stk_mins(
                ts_code=code,
                freq="1min",
                start_date=date + " 09:30:00",
                end_date=date + " 15:00:00",
            )
            source.to_parquet(file, index=False)
        frame = pd.read_parquet(file).sort_values("trade_time")
        dt = pd.to_datetime(frame.trade_time)
        result = capture.tail30_return(frame, day)
        require(
            dt.is_unique
            and dt.dt.normalize().eq(pd.Timestamp(day)).all()
            and frame.ts_code.eq(code).all()
            and result is not None
            and abs(frame.close.iloc[-1] - p.close[row.t, row.j]) < 1e-6,
            "补充分钟线不符",
        )
        match = (df.day == day) & (df.code == code)
        require(match.sum() == 1, "补充记录无法匹配")
        old = df.loc[match, "tail"].iloc[0]
        require(pd.isna(old) or old == result, "已有价格不符")
        df.loc[match, "tail"] = result
        items.append(
            dict(
                day=day,
                code=code,
                bars=len(frame),
                close=frame.close.iloc[-1],
                tail=result,
                sha256=sha256(file.read_bytes()).hexdigest(),
            )
        )
    require(df["tail"].notna().all(), "技术宽表尾盘仍有缺失")
    csv("technical/minute_sources.csv", pd.DataFrame(items))
    df.to_parquet(path, index=False)
    print("verified patches", len(items), flush=True)


def indicators(p, r, df):
    data, keep, _, _ = themes.source()
    close, vol = themes.load_market(p, keep)
    require(
        np.array_equal(close, np.load(OUT / "concept_close.npy"), equal_nan=True),
        "概念价格面板变化",
    )
    amount = np.full_like(close, np.nan)
    real = np.zeros_like(close, dtype=np.int32)
    for k, (_, name) in enumerate(keep):
        cols = [p.all_col[x] for x in sorted(data.CM[name]) if x in p.all_col]
        a = p.all_amount[: len(close), cols]
        real[:, k] = np.isfinite(a).sum(axis=1)
        amount[:, k] = np.where(real[:, k] >= 5, np.nansum(a, axis=1), np.nan)
    t, k, j = (r[key].to_numpy() for key in ("t", "k", "j"))
    for name, arr in themes.trends(close, amount, vol).items():
        r[name] = arr[t, k]
    require(((r.low >= 0) & (r.low <= r.t)).all(), "概念低点越界")
    r["gain"] = p.adj[t, j] / p.adj[r.low.to_numpy(), j] - 1
    r["liquid"] = real[t, k] >= 5
    r["market"] = df.bull.to_numpy()[r.rid.to_numpy()]


def connect(p, waves, df):
    raw = df[["code", "day", "t", "j"]].copy()
    raw["period"] = raw.day.map(receipts.window)
    raw["rid"] = raw.index
    evidence = pd.read_parquet(OUT / "financial_evidence.parquet")
    pool = raw.merge(
        evidence[["code", "period", "k"]], on=["code", "period"], how="inner"
    )
    r = receipts.ranked(evidence, pool)
    r["qualified"] = r.is_main | r.is_front
    reg = peers.registry(p, waves)
    signals = df[["t", "j"]].to_numpy(np.int32)
    rel = peers.group.relations(
        reg.cols, reg.mask, reg.times, reg.invalid, signals, 1, 120
    )
    member = np.load(OUT / "members.npy")
    require(member[r.k.to_numpy(), r.j.to_numpy()].all(), "财报命中在概念成分外")
    pairs = relevance.attach(r, p, member, reg, signals, rel)
    good = pairs[pairs.match].copy()
    indicators(p, good, df)
    # 与主检验共用接口，未计算的附加诊断不作为证据，也不写出。
    extra = [
        "core",
        "observed",
        "cap_rank",
        "max_rank",
        "also_profile",
        "confirmed_peer_count",
        "confirmed_peer",
    ]
    for key in extra:
        good[key] = None
    chosen = fin_universe.choose(good, "joint_fin").drop(columns=extra)
    require(
        (chosen.announced.to_numpy() < raw.loc[chosen.index, "day"].to_numpy()).all()
        and chosen.age.between(1, 120).all()
        and chosen.link.all()
        and (chosen.other.to_numpy() != raw.loc[chosen.index, "code"].to_numpy()).all(),
        "技术形态选股边界异常",
    )
    chosen.to_parquet(DIR / "chosen.parquet")
    meta = dict(
        rows=len(df),
        days=df.day.nunique(),
        members=len(pool),
        revealed=len(pairs),
        linked=len(good),
        chosen=len(chosen),
        missing=int(df["tail"].isna().sum()),
        online=int(df.online.sum()),
    )
    print(meta, flush=True)
    save("technical/coverage.json", meta)


def assets():
    a = events.assets()
    a.df = pd.read_parquet(DIR / "universe.parquet")
    a.original = events.lost(np.load(DIR / "industry_close.npy").T)
    events.with_book(a, "base")
    return a


def tape(a, mode):
    require(mode in ("online", "joint_fin"), "形态口径未知")
    if mode == "online":
        return events.tape(a, mode, stock=True)
    q = pd.read_parquet(DIR / "chosen.parquet")
    # 逐笔展示保留未知值，财务主规则不需要同伴的收入或市值名次。
    for col in ("cap_rank", "max_rank", "confirmed_peer_count", "confirmed_peer"):
        q[col] = None
    with patch.object(events, "universe", return_value=q):
        return events.tape(a, mode, stock=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--start", choices=("raw", "tails", "patch", "proof"), default="raw"
    )
    args = parser.parse_args()
    check()
    DIR.mkdir(exist_ok=True)
    p, waves = peers.load_panel()
    if args.start == "raw":
        wider(p, Market(p, replay=True))
    if args.start in ("raw", "tails"):
        tails(pd.read_parquet(DIR / "before_tail.parquet"))
    if args.start != "proof":
        repair(p)
    connect(p, waves, pd.read_parquet(DIR / "universe.parquet"))


if __name__ == "__main__":
    main()
