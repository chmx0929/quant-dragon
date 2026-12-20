"""在组合和单项的真实模拟账上拆分差值。对数收益可加，累计收益百分点不可直接相加。"""

from __future__ import annotations
from functools import lru_cache
import json
import numpy as np
import pandas as pd
from .panel import OUT, ROOT, digest
from .validation import persist
from .revisit import full_book
from .nested import all_plans
from .engine import CAP, SID, NORMAL, simulate


def split():
    table = pd.read_csv(OUT / "followup_summary.csv")
    by_year = pd.read_csv(OUT / "followup_yearly.csv")
    records = []
    for frame, labels in [
        (table, ["mode", "origin", "period"]),
        (by_year, ["mode", "origin", "year"]),
    ]:
        for key, g in frame.groupby(labels, sort=False):
            d = dict(zip(labels, key))
            v, discount, h, c = np.log1p(
                g.set_index("code").loc[["V4", "L50", "H12", "L50H"], "gain"].to_numpy()
            )
            a = (discount - v + c - h) / 2
            b = (h - v + c - discount) / 2
            records.append(
                dict(
                    **d, price=a, heat=b, total=c - v, interaction=c + v - h - discount
                )
            )
            assert abs(a + b - (c - v)) < 1e-12
    return records


def fills():
    f = pd.read_csv(OUT / "fills.csv")
    f = f[f["mode"].eq("matched")].copy()
    ref = f.loc[f.code == "V4"].set_index("buy")
    test = f.loc[f.code == "L50H"].set_index("buy")
    assert test.index.isin(ref.index).all()
    common = ref.loc[test.index]
    assert (common.symbol == test.symbol).all() and (common.sell == test.sell).all()
    delta = []
    for day, row in ref.iterrows():
        base = np.log1p(row.account_change)
        reason = []
        if day not in test.index:
            impact = -base
            event = "未成交"
            new = None
        else:
            new = test.loc[day]
            impact = np.log1p(new.account_change) - base
            if row.reserved != new.reserved:
                reason.append("减仓")
            if row.entry != new.entry:
                reason.append("降低买价")
            if row.bid != new.bid and row.entry == new.entry:
                reason.append("预定股数变化")
            event = "、".join(reason) or "不变"
        delta.append(
            dict(
                symbol=row.symbol,
                buy=day,
                signal=row.signal,
                sell=row.sell,
                action=event,
                bid_v4=row.bid,
                price_v4=row.entry,
                size_v4=row.reserved,
                gain_v4=row.stock_return,
                bid=new.bid if new is not None else np.nan,
                price=new.entry if new is not None else np.nan,
                size=new.reserved if new is not None else np.nan,
                gain=new.stock_return if new is not None else np.nan,
                logedge=impact,
            )
        )
    z = pd.DataFrame(delta)
    result = np.log(test.exit_nav.iloc[-1] / ref.exit_nav.iloc[-1])
    assert abs(z.logedge.sum() - result) < 1e-9
    return z


def exposure():
    b = full_book()
    x = b.x
    policies = all_plans(b, False)
    v, p = policies["V4"], policies["L50H"]
    annual = []
    ledgers = []
    for lo in (20170101, 20200101, 20240101, 20250116):
        f = simulate(x, p, lo)
        ref = simulate(x, v, lo)
        days = x.days.searchsorted(f.index)
        for year, z in f.groupby(f.index // 10000):
            t = x.days.searchsorted(z.index)
            bids = z.order.to_numpy() == 1
            cooling = b.values["lim_ratio20_60"][t] < 0.95
            high = b.values["board5"][t] >= 12
            q = ref.loc[z.index]
            annual.append(
                dict(
                    start=lo,
                    year=year,
                    days=len(z),
                    cool_days=cooling.sum(),
                    high_days=high.sum(),
                    orders=int(z.order.sum()),
                    strict=(bids & cooling).sum(),
                    half=(bids & high).sum(),
                    entered=int(z.bought.sum()),
                    better=int(
                        ((z.bought > 0) & (q.bought > 0) & (z.paid < q.paid)).sum()
                    ),
                    lost=int(((z.bought == 0) & (q.bought > 0)).sum()),
                    avg_board=b.m.board.iloc[t].mean(),
                    avg_mature=b.m.m_height.iloc[t].mean(),
                    avg_amount=b.m.amount.iloc[t].mean(),
                    avg_count=b.m["count"].iloc[t].mean(),
                )
            )
        if lo != 20200101:
            continue
        for t in days[f.order > 0]:
            if t + 1 >= len(x.days):
                continue
            sid = abs(int(p[t, SID]))
            src, j = x.bars.index[sid]
            assert t == src
            q = x.bars.values[src + 1, j]
            day = x.days[t + 1]
            entry = f.loc[day]
            old = ref.loc[day]
            price = entry.limit
            same = ref.loc[x.days[t], "order_id"] == p[t, SID]
            ledgers.append(
                dict(
                    signal=x.days[t],
                    symbol=x.stocks[sid],
                    branch=2903 if p[t, SID] > 0 else 1277,
                    day=day,
                    mean20=b.m["count"].iloc[t - 19 : t + 1].mean(),
                    prior60=b.m["count"].iloc[t - 60 : t].mean(),
                    heat5=b.values["board5"][t],
                    ratio=b.values["lim_ratio20_60"][t],
                    lowered=p[t, CAP] != v[t, CAP],
                    half=p[t, NORMAL] < v[t, NORMAL],
                    cap=p[t, CAP],
                    reservation=f.loc[x.days[t], "fraction"],
                    ref=q[0],
                    bid=price,
                    open=q[1],
                    high=q[2],
                    low=q[3],
                    clearance=price - q[3] if price > 0 and q[3] > 0 else None,
                    paid=entry.paid,
                    filled=bool(entry.bought),
                    v4_order=bool(same),
                    v4_bid=old.limit if same else np.nan,
                    v4_paid=old.paid if same else np.nan,
                    verified=bool(q[12]),
                )
            )
    return annual, ledgers


@lru_cache(None)
def pricefile(code):
    path = ROOT / "data/daily" / (code.replace(".", "_") + ".json")
    if not path.exists():
        return {}
    raw = json.loads(path.read_bytes())
    return {str(v["trade_date"]): v for v in raw}


@lru_cache(None)
def daily(day):
    path = ROOT / "data/a21337/quotes" / (day + ".parquet")
    if not path.exists():
        return None
    assert digest(path) == json.loads(path.with_suffix(".json").read_bytes())["sha256"]
    return pd.read_parquet(path)


def prices():
    b = full_book()
    x = b.x
    f = simulate(x, b.plan(allocation()), 20200101)
    rows = []
    for row in f.itertuples():
        if not row.id or row.Index < 20250101:
            continue
        t = x.days.searchsorted(row.Index)
        k = abs(int(row.id))
        code = x.stocks[k]
        day = str(row.Index)
        src, j = x.bars.index[k]
        assert src <= t - 1
        quote = x.bars.values[t, j]
        raw = daily(day)
        left = pricefile(code).get(day)
        right = raw.loc[code] if raw is not None and code in raw.index else None

        def check(r):
            if r is None:
                return None
            v = [r[k] for k in ("pre_close", "open", "high", "low", "close")]
            return bool(np.array_equal(np.rint(np.asarray(v) * 100), quote[:5]))

        rows.append(
            dict(
                day=day,
                symbol=code,
                archived=check(left),
                production=check(right),
                bought=bool(row.bought),
                sold=bool(row.sold),
            )
        )
    return pd.DataFrame(rows)


def allocation():
    from .nested import fixed

    return fixed()["L50H"]


def availability():
    # 只扫描已经封存的正式原件。研究数据不得用于填补交接链。
    folder = ROOT / "data/a21337/snapshot"
    anchor = "20261218"
    days = json.loads((folder / anchor / "calendar.json").read_bytes())["sessions"]
    end = days.index(anchor) + 1
    required = days[end - 61 : end]
    assert len(required) == 61
    rows = []
    for day in required:
        file = folder / day / "limits.parquet"
        row = dict(day=day, available=file.exists())
        if file.exists():
            ref = json.loads((file.parent / "manifest.json").read_bytes())["files"]
            assert digest(file) == ref[file.name]
            df = pd.read_parquet(file)
            up = df[df.limit.eq("U")]
            row.update(
                hits=up.index.nunique(),
                board=int(up.limit_times.fillna(1).max()) if len(up) else 0,
            )
        rows.append(row)
    return rows


if __name__ == "__main__":
    persist("attribution", split())
    z = persist("trades_changed", fills())
    print(z.groupby("action").logedge.agg(["size", "sum"]))
    a, d = exposure()
    persist("exposure", a)
    persist("orders", d)
    p = persist("price_check", prices())
    print(p[["archived", "production"]].apply(pd.Series.value_counts))
    tab = persist("available", availability())
    print("正式涨停档案", tab.available.sum(), len(tab))
