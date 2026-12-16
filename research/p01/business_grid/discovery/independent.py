"""独立解析逐日行业和价格角色，逐笔核对 P01 的候选、订单与净值。
不调用生产选股、退出、竞价判断或原回测的账户函数。波段内容另由前缀实验复核。
"""

from collections import defaultdict
from decimal import Decimal, ROUND_CEILING
from math import isfinite, sqrt
import pickle
import numpy as np
import pandas as pd
from datahub import v7_pit
from scripts.rebuild_tail30_cache import MIN_DIR
from ..peers import load_panel
from ..settings import OUT, START, END, COST, require
from .common import ROOT, init, table, dump

AUD = ROOT / "audit"
REF = OUT / "fresh_acceptance"


def input_series(p):
    days = pd.read_csv(OUT / "market_days.csv", dtype={"day": str, "stamp": str})
    raw = pickle.loads((OUT.parents[1] / "data/sentiment/series.pkl").read_bytes())
    limits = pickle.loads((OUT.parents[1] / "data/limit/limit_list.pkl").read_bytes())
    ma = pd.Series(p.index).rolling
    m7, m28, m56 = [ma(k).mean().shift().to_numpy() for k in (7, 28, 56)]
    for r in days.itertuples():
        d = p.days[r.t]
        require(d == r.day and r.score == int(float(raw[d])), "情绪错位 " + d)
        require(
            r.count == len({a["ts_code"] for a in limits[d] if a.get("ts_code")}),
            "涨停家数错位",
        )
        require((m7[r.t] > m28[r.t] > m56[r.t]) == r.bull, "指数多头错位")
    require(
        not days.loc[days.bull, "stamp"].notna().any(), "多头日已有实际快照，请重做诊断"
    )
    require(
        not v7_pit.proxy_history(v7_pit.PROXIES, END, cutoff="20:00:00"),
        "样本已有可用 ETF 代理",
    )
    return days


def grouped(p):
    # 先按代码逐日聚合等权涨跌，后续成交不引用缓存的行业信号。
    exposure = []
    bars = []
    docrows = []
    for t, d in enumerate(p.days[: p.pos[END] + 1]):
        mapping, doc = v7_pit.industry_for_signal(d)
        require(mapping and doc["effective"] <= d, "行业档案日期越界 " + d)
        obs = v7_pit.signal_day(doc["observed_at"], "20:00:00")
        docrows.append(
            dict(
                day=d,
                source=doc["source"],
                effective=doc["effective"],
                observed=obs,
                on_time=obs <= d,
                n=len(mapping),
            )
        )
        names = np.array([mapping.get(x, "") for x in p.all_codes], dtype=object)
        labels, ids, n = np.unique(names, return_counts=True, return_inverse=True)
        ids = ids.ravel()
        ret = p.all_pct[t]
        good = np.isfinite(ret)
        count = np.bincount(ids[good], minlength=len(labels))
        amount = np.bincount(ids, weights=np.nan_to_num(p.all_amount[t]))
        gain = np.bincount(
            ids[good], weights=ret[good], minlength=len(labels)
        ) / np.maximum(count, 1)
        bars.append(
            {
                name: (float(gain[i] / 100), float(amount[i]), int(n[i]))
                for i, name in enumerate(labels)
                if name and count[i]
            }
        )
        if t >= p.pos[START]:
            exposure.append({p.col[c]: mapping[c] for c in p.codes if c in mapping})
        else:
            exposure.append({})
    table(AUD / "industry_dates.csv", pd.DataFrame(docrows))
    hist = {}
    for name in set().union(*(a.keys() for a in bars)):
        r, v, n = np.array([q.get(name, (np.nan, np.nan, 0)) for q in bars]).T
        levels = np.cumprod(1 + np.nan_to_num(r))
        levels[np.isnan(r)] = np.nan
        hist[name] = r, v, n, levels
    return exposure, hist


def sector(t, bar, bull):
    ret, amt, n, levels = bar
    if n[t] < 5:
        return
    z = levels[t - 60 : t]
    if (
        not np.isfinite(z).all()
        or levels[t] <= z[-7:].mean()
        or z[-10:].mean() < z[-30:].mean() < z.mean()
    ):
        return
    if bull and not z[-7:].mean() > z[-28:].mean() > z[-56:].mean():
        return
    pct = ret[t - 20 : t]
    trade = amt[t - 20 : t]
    if trade[pct > 0].sum() < trade[pct < 0].sum():
        return
    low = t - 250 + int((1 + np.nan_to_num(ret[t - 250 : t + 1])).cumprod().argmin())
    strength = float(np.prod(1 + ret[t - 5 : t]) - 1)
    return low, strength


def minute(code, days):
    f = MIN_DIR / (code.replace(".", "_") + ".parquet")
    if not f.is_file():
        return {}
    bars = pd.read_parquet(f, columns=["trade_time", "close"], use_threads=False)
    dates = pd.to_datetime(bars.trade_time)
    keep = (dates.dt.hour * 60 + dates.dt.minute).between(871, 900)
    price = pd.Series(bars.close.to_numpy()[keep], index=dates[keep])
    out = {}
    for d in days:
        exact = pd.date_range(d + " 14:31", periods=30, freq="min")
        a = price[price.index.isin(exact)].sort_index()
        if a.index.equals(exact) and (a > 0).all() and np.isfinite(a).all():
            out[d] = float((a.iloc[-1] / a.iloc[0] - 1) * 100)
    return out


def stocks(p, days, exposure, hist):
    cap = np.load(OUT / "daily_cap.npy", mmap_mode="r")
    ix = np.array([p.all_col.get(c, -1) for c in p.codes])
    data = []
    for r in days.itertuples():
        t = r.t
        if r.score < 40 or r.count < 50:
            continue
        mv = cap[t, ix]
        elig = (
            p.available[t]
            & (p.amount[t] >= 100000)
            & (mv > 0)
            & (mv <= 800)
            & (ix >= 0)
        )
        for j in np.flatnonzero(elig & (p.pct[t] > 5.5) & (p.pct[t] <= 9.5)):
            z = p.adj[t - 60 : t, j]
            if not np.isfinite(z).all():
                continue
            m5, m7, m20, m28, m60 = [z[-k:].mean() for k in [5, 7, 20, 28, 60]]

            def above(x, y):
                return x > y and x - y > 1e-12 * max(abs(x), abs(y))

            if not (
                above(m5, m20) and above(m20, m60) and above(p.adj[t, j], max(m7, m28))
            ):
                continue
            a = p.amount[t - 20 : t, j]
            b = p.pct[t - 20 : t, j]
            if (
                above(z[-1], z[-8:-1].mean())
                or p.amount[t, j] <= 1.1 * a[-5:].mean()
                or a[b > 0].sum() < a[b < 0].sum()
            ):
                continue
            name = exposure[t].get(j)
            if name not in hist:
                continue
            ind = sector(t, hist[name], r.bull)
            if ind is None:
                continue
            low, strength = ind
            px = p.adj[low, j]
            if not isfinite(px) or not 0 < px <= p.adj[t, j]:
                continue
            data.append(
                dict(
                    t=t,
                    j=int(j),
                    day=r.day,
                    code=p.codes[j],
                    sector=name,
                    strength=strength,
                    gain=p.adj[t, j] / px - 1,
                    pct=p.pct[t, j],
                    bull=r.bull,
                )
            )
    df = pd.DataFrame(data)
    out = {}
    for c, g in df.groupby("code"):
        out.update({(d, c): v for d, v in minute(c, set(g.day)).items()})
    df["tail"] = [out.get((r.day, r.code), np.nan) for r in df.itertuples()]
    table(AUD / "before_concept.csv", df)
    return df[df["tail"] <= 0.75].copy()


class Peer:
    def __init__(self, p, groups):
        self.p = p
        self.groups = groups
        self.locks = defaultdict(list)
        for w in groups:
            for j, role in zip(w.members, w.masks, strict=True):
                self.locks[j].append(
                    (bool(role), w.confirmed, int(role).bit_count(), -w.wave, int(role))
                )

    def lock(self, t, j):
        valid = [
            v
            for v in self.locks[j]
            if t - 120 <= v[1] < t and self.p.suitable[v[1] : t + 1, j].all()
        ]
        if not valid:
            return -1, 0
        *_, negative, role = max(valid)
        return -negative, role

    def status(self, t, j, wave):
        if wave < 0:
            return False, False, 0, 0, 0, 0
        w = self.groups[wave]
        p = self.p
        require(w.confirmed < t and j in w.members, "联动使用当日、未来或错配成员")
        ok = []
        for other, mask in zip(w.members, w.masks, strict=True):
            if other == j or not p.bounded[t, other] or not p.available[t, other]:
                continue
            if not p.suitable[w.confirmed : t + 1, other].all():
                continue
            value = p.mark[t, other] / p.mark[t - 1, other] - 1
            if np.isfinite(value):
                ok.append((float(value), mask))
        up = sum(a > 1e-10 for a, b in ok)
        strong = (
            len(ok) >= 4
            and up >= 0.6 * len(ok)
            and sum(a for a, b in ok) / len(ok) >= 0.01 - 1e-10
        )
        weak = False
        counts = []
        for mask in (4, 8):
            vals = [a for a, b in ok if b & mask]
            counts.append(len(vals))
            if (
                len(vals) >= 2
                and sum(v < -1e-10 for v in vals) >= 0.6 * len(vals)
                and sum(vals) / len(vals) <= -0.01 + 1e-10
            ):
                weak = True
        return bool(strong), weak, len(ok), up, *counts


def rank(df, peer):
    info = []
    for r in df.itertuples():
        wave, role = peer.lock(r.t, r.j)
        info.append((wave, role, *peer.status(r.t, r.j, wave)))
    q = df.copy()
    names = ["wave", "role", "strong", "weak", "n", "up", "flex_n", "followers_n"]
    q[names] = pd.DataFrame(info, index=q.index)
    order = ["t", "strong", "strength", "pct", "gain", "j"]
    q = (
        q[~q.weak]
        .sort_values(order, ascending=[True, False, False, True, False, True])
        .reset_index(drop=True)
    )
    q["rank"] = q.groupby("t").cumcount() + 1
    return q


def match(p, t, j, is_buy):
    op = p.open[t, j]
    lower = p.floor[t, j]
    upper = p.ceiling[t, j]
    if p.halted[t, j] or not (0 < lower < upper < 99999 and lower <= op <= upper):
        return False
    if is_buy:
        ref = Decimal(str(p.pre_close[t, j]))
        threshold = (ref * Decimal("1.03")).quantize(
            Decimal("0.01"), rounding=ROUND_CEILING
        )
        return bool(p.valid[t, j] and op < upper and Decimal(str(op)) < threshold)
    return bool(op > lower)


def replay(p, days, peer, selected):
    first = {r.t: r for r in selected.drop_duplicates("t").itertuples()}
    navs = []
    records = []
    held = None
    cost = sqrt(1 - COST)
    cash = 1.0
    lag = {r.t: r.score for r in days.itertuples()}
    pending = False
    entry = None
    bid = None
    for date in days.itertuples():
        t, d = date.t, date.day
        sold = bought = miss = delayed = 0
        if bid is not None:
            require(held is None and not pending and bid.t == t - 1, "同开盘换仓或递补")
            if match(p, t, bid.j, True):
                held = bid
                j = bid.j
                entry = t
                units = cash * cost / (p.factor[t, j] * p.open[t, j])
                cash = 0.0
                peak = 0.0
                bought = 1
                records[-1].update(entry=d, buy=p.open[t, j], buy_factor=p.factor[t, j])
            else:
                miss = 1
            bid = None
        if held and pending:
            require(t > entry, "违反 T+1")
            if match(p, t, j, False):
                cash = units * p.open[t, j] * p.factor[t, j] * cost
                records[-1].update(
                    exit=d,
                    net=cash / records[-1]["spent"] - 1,
                    sell=p.open[t, j],
                    sell_factor=p.factor[t, j],
                )
                held = None
                pending = False
                sold = 1
            else:
                delayed = 1
        value = cash
        if held:
            value = units * p.mark[t, j]
            if not pending:
                v = p.close[t, j] * p.factor[t, j]
                peak = max(peak, v)
                protect = lag[t - 1] > 95 and p.index[t] >= p.index[t - 7 : t].mean()
                weak = peer.status(t, j, held.wave)[1]
                draw = v <= peak * 0.95 + 1e-12
                timeout = t - entry >= 3
                if weak or (not protect and (draw or timeout)):
                    records[-1].update(
                        exit_signal=d,
                        weak_exit=weak,
                        trail=bool(draw and not protect),
                        expiry=bool(timeout and not protect),
                    )
                    pending = True
        elif t in first:
            bid = first[t]
            records.append(
                dict(
                    signal=d,
                    code=bid.code,
                    spent=cash,
                    wave=bid.wave,
                    strong=bid.strong,
                    entry="",
                    exit_signal="",
                    exit="",
                    net=np.nan,
                )
            )
        navs.append(
            dict(
                day=d,
                nav=value,
                cash=cash,
                positions=int(held is not None),
                bids=int(bid is not None),
                pending=int(pending),
                buys=bought,
                sells=sold,
                missed=miss,
                delayed=delayed,
            )
        )
    return pd.DataFrame(records), pd.DataFrame(navs)


def validate(df, orders, nav):
    target = pd.read_csv(REF / "decisions.csv", dtype={"signal": str})
    # 验收文件 rank 是行业原始顺序，实际第一名取强群优先后的 first_12。
    df = df.copy()
    df["first_12"] = df["rank"] == 1
    df = df.sort_values(
        ["t", "strength", "pct", "gain", "j"],
        ascending=[True, False, True, False, True],
    ).reset_index(drop=True)
    df["rank"] = df.groupby("t").cumcount() + 1
    df.loc[df.wave < 0, "role"] = -1
    for col in [
        "signal",
        "code",
        "rank",
        "first_12",
        "wave",
        "role",
        "weak",
        "strong",
        "n",
        "up",
        "flex_n",
        "followers_n",
    ]:
        x = df["day" if col == "signal" else col].to_numpy()
        require(np.array_equal(x, target[col].to_numpy()), "候选不符 " + col)
    expected = pd.read_csv(
        REF / "orders.csv",
        dtype={k: str for k in ("signal", "entry", "exit_signal", "exit")},
    )
    for col in ["signal", "code", "entry", "exit_signal", "exit"]:
        require(
            orders[col].fillna("").equals(expected[col].fillna("")), "订单差异 " + col
        )
    errors = {}
    for col in ("net", "spent"):
        errors[col] = float((orders[col] - expected[col]).abs().max())
    base = pd.read_csv(REF / "nav.csv", dtype={"day": str})
    for col in base:
        if col == "day":
            require(nav[col].equals(base[col]), "日期错位")
        else:
            errors[col] = float((nav[col] - base[col]).abs().max())
    require(max(errors.values()) < 1e-10, "逐日状态差异 " + str(errors))
    return errors


def main(reuse=False):
    init()
    p, waves = load_panel()
    peer = Peer(p, waves)
    days = input_series(p)
    if reuse:
        prior = pd.read_csv(
            AUD / "before_concept.csv", dtype={"day": str}, float_precision="round_trip"
        )
        stocks0 = prior[prior["tail"] <= 0.75].copy()
    else:
        print("industry", flush=True)
        exposure, hist = grouped(p)
        print("candidates", flush=True)
        stocks0 = stocks(p, days, exposure, hist)
    all_rank = rank(stocks0, peer)
    table(AUD / "industry_candidates.csv", all_rank)
    orig = all_rank[~all_rank.bull].reset_index(drop=True)
    print("audit", len(all_rank), len(orig), flush=True)
    orders, nav = replay(p, days, peer, orig)
    table(AUD / "orders.csv", orders)
    table(AUD / "daily.csv", nav)
    errors = validate(orig, orders, nav)
    result = dict(
        match=errors,
        days=len(days),
        bull=int(days.bull.sum()),
        bull_open=int((days.bull & (days.score >= 40) & (days["count"] >= 50)).sum()),
        stamp=int(days.stamp.notna().sum()),
        bull_stamp=int(days[days.bull].stamp.notna().sum()),
        candidates=len(orig),
        unlinked=int((orig.wave < 0).sum()),
        orders=len(orders),
        closed=int(orders.net.count()),
        unlinked_closed=int(((orders.wave < 0) & orders.net.notna()).sum()),
        buy_delayed=int(nav.missed.sum()),
        sell_delayed=int(nav.delayed.sum()),
        factor_events=int(
            (orders.net.notna() & (orders.buy_factor != orders.sell_factor)).sum()
        ),
        equity=float(nav.nav.iloc[-1]),
        dd=float((1 - nav.nav / nav.nav.cummax()).max()),
    )
    dump(AUD / "independent.json", result)
    print(result)


if __name__ == "__main__":
    main()
