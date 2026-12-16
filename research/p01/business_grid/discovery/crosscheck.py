"""用独立下载的行情核验基准订单，复算情绪、交易税费及竞价量单位。"""

from concurrent.futures import ThreadPoolExecutor
import pickle
import numpy as np
import pandas as pd
from ..settings import OUT, ROOT as PROJECT, START, END, require
from ..peers import load_panel
from .common import init, table, dump, digest
from .inputs import query
from .independent import AUD

PRICES = AUD / "prices"


def quotes(code):
    path = PRICES / (code + ".parquet")
    if path.exists():
        return pd.read_parquet(path)
    keys = ["trade_date", "ts_code"]
    data = []
    for name, fields in (
        ("daily", "open,high,low,close,amount,pct_chg,pre_close"),
        ("stk_limit", "up_limit,down_limit"),
        ("adj_factor", "adj_factor"),
    ):
        args = dict(
            ts_code=code,
            start_date=START,
            end_date=END,
            fields="trade_date,ts_code," + fields,
        )
        z = query(name, **args)
        require(
            0 < len(z) <= 1192 and z.ts_code.eq(code).all() and z.trade_date.is_unique,
            "原价覆盖异常 " + code + " " + name,
        )
        data.append(z)
    out = (
        data[0]
        .merge(data[1], how="left", on=keys, validate="one_to_one")
        .merge(data[2], how="left", on=keys, validate="one_to_one")
    )
    table(path, out)
    return out


def refresh():
    PRICES.mkdir(exist_ok=True, parents=True)
    orders = pd.read_csv(AUD / "orders.csv")
    codes = orders.code.unique()
    with ThreadPoolExecutor(max_workers=3) as pool:
        for i, _ in enumerate(pool.map(quotes, codes)):
            if (i + 1) % 24 == 0:
                print("source", i + 1, len(codes), flush=True)
    return codes


def validate(p, codes):
    records = []
    issues = []
    columns = dict(
        open="open",
        close="close",
        pre_close="pre_close",
        pct_chg="pct",
        amount="amount",
        up_limit="ceiling",
        down_limit="floor",
        adj_factor="factor",
    )
    sample = pd.read_csv(
        AUD / "orders.csv", dtype={"signal": str, "entry": str, "exit": str}
    )
    days = {}
    for r in sample.itertuples():
        days.setdefault(r.code, set()).update(
            [r.signal, p.days[p.pos[r.signal] + 1], r.exit]
        )
    for c in codes:
        j = p.col[c]
        q = quotes(c).sort_values("trade_date")
        trading = [
            d
            for t, d in enumerate(p.days)
            if START <= d <= END and np.isfinite(p.open[t, j])
        ]
        diff = set(trading) ^ set(q.trade_date)
        for day in diff:
            issues.append(
                dict(day=day, code=c, field="coverage", affects_order=day in days[c])
            )
        t = q.trade_date.map(p.pos).to_numpy(int)
        r = dict(
            code=c,
            quotes=len(t),
            different_days=len(diff),
            sha256=digest(PRICES / (c + ".parquet")),
        )
        for label, attr in columns.items():
            a = getattr(p, attr)[t, j]
            b = q[label].to_numpy(float)
            unequal = ~np.isclose(a, b, atol=1e-8, rtol=0, equal_nan=True)
            r[label] = int(unequal.sum())
            for i in np.flatnonzero(unequal):
                day = p.days[t[i]]
                issues.append(
                    dict(
                        day=day,
                        code=c,
                        field=label,
                        archived=a[i],
                        current=b[i],
                        affects_order=day in days[c],
                    )
                )
        records.append(r)
    df = pd.DataFrame(records)
    table(AUD / "price_revisions.csv", df)
    out = pd.DataFrame(
        issues, columns=["day", "code", "field", "archived", "current", "affects_order"]
    )
    table(AUD / "price_exceptions.csv", out)
    return dict(
        codes=len(codes),
        quotes=int(df.quotes.sum()),
        gaps=int(df.different_days.sum()),
        issues=len(out),
        order_issues=int(out.affects_order.sum()),
    )


def sentiment(p):
    from scripts.sentiment_daily import score_of

    raw = PROJECT / "data/limit"
    a = pickle.loads((raw / "limit_list.pkl").read_bytes())
    z = pickle.loads((raw / "limit_list_z.pkl").read_bytes())
    days = pd.read_csv(OUT / "market_days.csv", dtype={"day": str})
    diag = []
    for r in days.itertuples():
        d = r.day
        ret = p.all_pct[r.t - p.sector_start]
        up = int((ret > 0).sum())
        down = int((ret < 0).sum())
        u = a[d]
        n = len(u)
        high = max((int(x.get("limit_times") or 1) for x in u), default=0)
        missing = d not in z
        broken = len(z.get(d, []))
        score = score_of(up, down, n, broken, high)[0]
        old = score_of(
            up, down, n, sum(int(x.get("open_times") or 0) > 0 for x in u), high
        )[0]
        diag.append(
            dict(
                day=d,
                up=up,
                down=down,
                limits=n,
                unique=r.count,
                broken=broken,
                missing=missing,
                archive=r.score,
                recalc=score,
                former=old,
                gates=(score >= 40) != (r.score >= 40),
                protection=(score > 95) != (r.score > 95),
            )
        )
    out = pd.DataFrame(diag)
    table(AUD / "sentiment.csv", out)
    return dict(
        unavailable=int(out.missing.sum()),
        unequal=int((out.recalc != out.archive).sum()),
        old_score=int((out.former == out.archive).sum()),
        gate_difference=int(out.gates.sum()),
        protection=int(out.protection.sum()),
    )


def volumes(p):
    q = np.load(OUT / "opening/shares.npy", mmap_mode="r")
    a = np.load(OUT / "opening/amount.npy", mmap_mode="r")
    records = []
    for key, first, last in [
        ("proxy", START, "20250115"),
        ("observed", "20250116", END),
    ]:
        i = np.arange(p.pos[first], p.pos[last] + 1)
        with np.errstate(all="ignore"):
            unit = a[i] / q[i] / p.open[i]
        valid = np.isfinite(unit) & (unit > 0)
        require(valid.any(), "缺开盘量")
        v = np.quantile(unit[valid], [0.01, 0.5, 0.99])
        records.append(
            dict(source=key, n=int(valid.sum()), p1=v[0], median=v[1], p99=v[2])
        )
    table(AUD / "units.csv", pd.DataFrame(records))
    return records


def main():
    init()
    codes = refresh()
    p, _ = load_panel()
    report = dict(prices=validate(p, codes), sentiment=sentiment(p), units=volumes(p))
    dump(AUD / "revisions.json", report)
    print(report)


if __name__ == "__main__":
    main()
