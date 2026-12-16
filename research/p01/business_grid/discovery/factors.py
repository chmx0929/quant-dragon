"""逐日市场和主板个股特征。今日收盘后才做选择，所有前窗显式右移。"""

from time import perf_counter
import numpy as np
import pandas as pd
from research.p01.verify_online import PRICE
from ..settings import OUT, START, END, require
from ..peers import load_panel
from .links import DIR, blocks
from . import warmup
from .common import init, table, digest


def lag(x, k=1):
    z = np.empty_like(x, dtype=float)
    z.fill(np.nan)
    if k == 0:
        return x
    z[k:] = x[:-k]
    return z


def roll(x, k, how="mean", skip=1):
    z = pd.DataFrame(x).rolling(k)
    a = getattr(z, how)()
    if skip:
        a = a.shift(skip)
    return a.to_numpy(copy=False)


def ratio(z, y):
    return (z / y - 1) * 100.0


def market(p, stock):
    df = pd.read_csv(OUT / "market_days.csv", dtype={"day": str})
    valid = p.available & p.bounded & np.isfinite(p.ret)
    size = np.maximum(1, valid.sum(axis=1))
    a = np.where(valid, p.pct, 0.0)
    broad = np.cumprod(1 + a.sum(axis=1) / size / 100)
    amount = np.nansum(np.where(valid, p.amount, 0.0), axis=1)
    ib = p.index
    fields = {}
    for k in (1, 3, 5, 10, 20, 60):
        fields["m" + str(k)] = ratio(ib, lag(ib, k))
        fields["e" + str(k)] = ratio(broad, lag(broad, k))
    for k in (5, 20, 60):
        fields["m_ma" + str(k)] = ratio(ib, roll(ib, k)[:, 0])
        fields["e_ma" + str(k)] = ratio(broad, roll(broad, k)[:, 0])
    fields.update(
        advance=(a > 0).sum(axis=1) / size,
        over5=(a >= 5).sum(axis=1) / size,
        under5=(a <= -5).sum(axis=1) / size,
        down_stop=((p.close <= p.floor + 1e-8) & valid).sum(axis=1),
        up_stop=((p.close >= p.ceiling - 1e-8) & valid).sum(axis=1),
        market_vol=amount / roll(amount, 10)[:, 0],
        above20=((stock["ma20"] > 0) & valid).sum(axis=1) / size,
        above5=((stock["ma5"] > 0) & valid).sum(axis=1) / size,
        break20=((stock["high20"] > 0) & valid).sum(axis=1) / size,
        dispersion=np.sqrt((a * a).sum(axis=1) / size),
    )
    for key in ("advance", "above20", "up_stop", "down_stop", "above5"):
        fields[key + "_prev"] = lag(fields[key])
        fields[key + "_5"] = roll(fields[key], 5)[:, 0]
    take = df.t.to_numpy()
    z = df[["t", "day", "score", "count", "bull"]].copy()
    for name, x in fields.items():
        z[name] = x[take]
    require(np.isfinite(z.drop(columns="day").to_numpy(float)).all(), "大盘特征缺失")
    return z


def concepts(close):
    d = {}
    for k in (1, 3, 5, 10, 20, 60):
        d[f"r{k}"] = ratio(close, lag(close, k))
    for k in (5, 7, 10, 20, 28, 30, 56, 60):
        d[f"ma{k}"] = ratio(close, roll(close, k))
    d["high20"] = ratio(close, roll(close, 20, "max"))
    d["std20"] = roll(d["r1"], 20, "std")
    d["bull"] = ((d["ma7"] < d["ma28"]) & (d["ma28"] < d["ma56"])).astype(float)
    d["normal"] = (
        (d["ma7"] > 0)
        & ~((d["ma10"] > d["ma30"]) & (d["ma30"] > d["ma60"]))
        & np.isfinite(d["ma60"])
    ).astype(float)
    d["prior5"] = lag(d["r5"])
    return {k: v.astype("float32") for k, v in d.items()}


def technical(p):
    # 价格比值使用当日复权因子，实际限价单一律用未复权开盘及官方参考价。
    close = p.adj
    op = p.aopen
    hi = p.high * p.factor
    with np.load(PRICE, allow_pickle=False) as src:
        require(
            np.array_equal(src["codes"], p.codes)
            and np.array_equal(src["days"], p.days),
            "OHLC 不匹配",
        )
        lo = src["low"] * p.factor
    price = lag(close)
    ref = p.pre_close * p.factor
    cap = np.load(OUT / "daily_cap.npy", mmap_mode="r")
    mv = cap[:, [p.all_col.get(c, -1) for c in p.codes]].copy()
    for j, c in enumerate(p.codes):
        if c not in p.all_col:
            mv[:, j] = np.nan
    d = {}

    def add(key, val):
        d[key] = val.astype(np.float32, copy=False)

    add("price", p.close)
    add("r1", p.pct)
    add("gap", ratio(op, ref))
    add("body", ratio(close, op))
    add("swing", (hi - lo) / ref * 100)
    add("upper", (hi - np.maximum(close, op)) / ref * 100)
    add("lower", (np.minimum(close, op) - lo) / ref * 100)
    add("location", np.where(hi - lo > 1e-12, (close - lo) / (hi - lo), 0.5))
    add("amount", p.amount / 100000)
    add("mv", mv)
    add("turn", d["amount"] / mv * 100)
    add("gap_high", ratio(hi, ref))
    add("gap_low", ratio(lo, ref))
    add(
        "pct_rank",
        pd.DataFrame(np.where(p.available, p.pct, np.nan))
        .rank(axis=1, pct=True)
        .to_numpy(),
    )
    add("ret_y", lag(p.pct))
    add("body_y", lag(d["body"]))
    add("vol_y", lag(p.amount) / roll(p.amount, 5, skip=2))
    for k in (2, 3, 5, 10, 20, 40, 60, 120):
        add(f"r{k}", ratio(close, lag(close, k)))
    for k in (3, 5, 7, 10, 20, 28, 30, 60, 120):
        y = roll(close, k)
        add(f"ma{k}", ratio(close, y))
        if k in (5, 7, 10, 20):
            add(f"before{k}", lag(d[f"ma{k}"]))
        if k in (5, 10, 20, 60):
            add(f"slope{k}", ratio(y, lag(y, 5)))
        if k in (5, 10, 20):
            add(f"touch{k}", ratio(lo, y))
    for k in (3, 5, 10, 20, 60, 120):
        h, bottom = roll(hi, k, "max"), roll(lo, k, "min")
        add(f"high{k}", ratio(close, h))
        add(f"low{k}", ratio(close, bottom))
        if k in (5, 20, 60):
            add(f"width{k}", ratio(h, bottom))
    for k in (5, 10, 20, 60):
        add(f"vol{k}", p.amount / roll(p.amount, k))
        add(f"std{k}", roll(p.pct, k, "std"))
        if k in (5, 20):
            add(f"up{k}", roll((p.pct > 0).astype(float), k, "sum"))
            add(f"top{k}", roll(p.pct, k, "max"))
            add(f"bottom{k}", roll(p.pct, k, "min"))
            add(
                f"ema{k}",
                ratio(
                    close,
                    pd.DataFrame(close)
                    .ewm(span=k, adjust=False, min_periods=k)
                    .mean()
                    .to_numpy(),
                ),
            )
    for k in (5, 14):
        positive = roll(np.maximum(p.pct, 0.0), k, skip=0)
        absolute = roll(np.abs(p.pct), k, skip=0)
        add(f"rsi{k}", positive / np.maximum(absolute, 1e-8) * 100)
    tr = (np.maximum(hi, ref) - np.minimum(lo, ref)) / ref * 100
    add("atr14", roll(tr, 14, skip=0))
    z = (p.close >= p.ceiling - 1e-8) & p.bounded
    add("hit", z)
    add("touched", (p.high >= p.ceiling - 1e-8) & p.bounded)
    add("hit_y", lag(z))
    add("recent_hit", roll(z, 10, "sum"))
    add("recent_touch", roll(d["touched"], 5, "sum"))
    add("below5", roll(d["ma5"] < 0, 3, "sum"))
    add("acc5", d["r5"] - lag(d["r5"], 5))
    add("premium", p.pct - lag(p.pct))
    add("flow20", roll(np.sign(p.pct) * p.amount, 20) / roll(p.amount, 20))
    add(
        "pressure",
        roll((d["location"] - 0.5) * p.amount, 5, skip=0) / roll(p.amount, 5, skip=0),
    )
    add(
        "efficiency",
        ratio(price, lag(price, 20)) / (roll(np.abs(p.pct), 20, "sum") + 1.0e-8),
    )
    add("acc_volume", roll(p.amount, 5) / roll(p.amount, 20))
    add("absorb", (price - lo) / ref * 100)
    return d


def main():
    init()
    tic = perf_counter()
    p, _ = load_panel()
    warmup.apply(p)
    with np.errstate(divide="ignore", invalid="ignore"):
        factors = technical(p)
        context = market(p, factors)
        concepts0 = concepts(np.load(OUT / "concept_close.npy"))
    table(DIR / "market.csv", context)
    np.savez(DIR / "themes.npz", **concepts0)
    print(
        "built",
        len(factors),
        len(concepts0),
        round(perf_counter() - tic, 1),
        flush=True,
    )
    records = []
    for t, stop in blocks(p):
        q = pd.read_parquet(DIR / f"links_{t}.parquet", columns=["t", "j"])
        i = q.t.to_numpy(int)
        j = q.j.to_numpy(int)
        require(
            i.min() == t and i.max() == stop - 1 and p.available[i, j].all(),
            "股日索引不一致",
        )
        x = pd.DataFrame({name: v[i, j] for name, v in factors.items()}).replace(
            [np.inf, -np.inf], np.nan
        )
        require(
            x[["price", "amount", "r1", "swing", "location"]].notna().all().all(),
            "真实报价字段缺失",
        )
        file = DIR / f"stock_{t}.parquet"
        table(file, x)
        records.append(
            dict(
                t=t,
                n=len(q),
                sha256=digest(file),
                missing_mv=int(x.mv.isna().sum()),
                coverage=int(x.ma60.notna().sum()),
            )
        )
    table(DIR / "stock.csv", pd.DataFrame(records))
    require(
        context.day.iloc[0] == START and context.day.iloc[-1] == END, "市场日历异常"
    )
    print("stored", sum(x["n"] for x in records), round(perf_counter() - tic, 1))


if __name__ == "__main__":
    main()
