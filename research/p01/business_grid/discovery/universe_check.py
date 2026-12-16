"""按原始行情和上市档案复算全部技术观察拟单，包括实际账户没有使用的证券。"""

import argparse
from types import SimpleNamespace
from time import perf_counter
import numpy as np
import pandas as pd
from . import guarded, order_audit as oa, period_bank as pb, pool, strict
from .common import init, table, dump, digest
from ..settings import require
from .. import risk_view

DIR = guarded.DIR / "whole_audit"


def choices(b):
    k, t = np.where(b.picks >= 0)
    j = b.picks[k, t]
    p = b.a.p
    t0 = b.a.begin
    e = t + t0 + 1
    close = b.sold[k, t]
    require(
        np.all((close < 0) | (close > t + 1)) and (close <= len(b.dates)).all(),
        "T+1或样本边界有误",
    )
    days = (
        np.asarray(p.days[: b.a.stop] + [""])
        if isinstance(p.days, list)
        else np.r_[np.array(p.days[: b.a.stop]), [""]]
    )
    require(np.array_equal(days[t0:-1], b.dates), "日期与账户不符")
    return pd.DataFrame(
        dict(
            expert=k,
            sale=b.book.sell.to_numpy()[k],
            cap=b.book.cap.to_numpy()[k],
            t=t + t0,
            j=j,
            code=np.array(p.codes)[j],
            signal=days[e - 1],
            entry=np.where(close >= 0, days[e], ""),
            exit=np.where(
                (close >= 0) & (close < len(b.dates)),
                days[np.maximum(t0 + close, 0)],
                "",
            ),
            exit_signal="",
            buy=p.open[np.minimum(e, b.a.stop - 1), j],
            wave=b.tags.wave[e - 1, j],
            k=b.tags.theme[e - 1, j],
        )
    )


def tickets(b, frame):
    tic = perf_counter()
    q = oa.quotations()
    keys = ["signal", "code", "cap"]
    # 开盘撤单与成交先单独验算。后面的 sales 从持仓首日逐日重建卖点。
    unique = frame.drop_duplicates(keys).assign(exit="")
    checks = pd.DataFrame([oa.check_ticket(b.a, q, r) for r in unique.itertuples()])
    got = frame.merge(
        checks[keys + ["entry", "decision"]],
        on=keys,
        suffixes=("", "_reference"),
        validate="many_to_one",
    )
    require(
        len(got) == len(frame) and got.entry.eq(got.entry_reference).all(),
        "相同报价成交不一致",
    )
    require((frame.k >= 0).all() and (frame.wave >= 0).all(), "同群或概念缺失")
    times = np.array([u.confirmed for u in b.a.waves])
    require((times[frame.wave] < frame.t).all(), "同日确认联动不可用")
    print(
        "entries", len(frame), len(checks), round(perf_counter() - tic, 2), flush=True
    )
    return checks


def releases(orders, forward):
    from . import forward_source as fs

    fields = ["ts_code", "ann_date", "float_date"]
    original = pd.read_parquet(pool.SOURCE / "float.parquet")
    direct = pd.DataFrame(risk_view.snapshot()[0])
    extra = [
        fs.load(forward / "source", "share_float", f.stem)
        for f in sorted((forward / "source/share_float").glob("*.parquet"))
    ]
    u = pd.concat([original, direct, *extra], ignore_index=True)
    require(len(extra) > 0 and all(c in u for c in fields), "流通来源不全")
    u["share_type"] = u.share_type.fillna("")
    x = u.groupby(["ts_code", "float_date"], as_index=False).agg(
        ann_date=("ann_date", "min"),
        nature=("share_type", lambda a: "、".join(sorted(set(a) - {""}))),
    )
    purchases = (
        orders[orders.entry.ne("")]
        .drop_duplicates(["signal", "code"])[["signal", "code", "entry"]]
        .copy()
    )
    purchases["until"] = (
        pd.to_datetime(purchases.entry) + pd.Timedelta(days=30)
    ).dt.strftime("%Y%m%d")
    c = purchases.merge(x.rename(columns={"ts_code": "code"}), on="code")
    y = c[c.float_date.between(c.entry, c.until)].copy()
    y["before"] = y.ann_date < y.entry
    y["days"] = (pd.to_datetime(y.float_date) - pd.to_datetime(y.entry)).dt.days
    case = pd.read_csv(
        oa.ec.DIR / "cases_verified/open_seen.csv", dtype=str, keep_default_na=False
    )
    pairs = purchases.merge(case, on="code")
    conflict = pairs[
        (pairs.start <= pairs.entry) & (pairs.end.eq("") | (pairs.entry < pairs.end))
    ]
    table(DIR / "conflicts.csv", conflict)
    table(DIR / "notices.csv", y)
    table(DIR / "potential.parquet", purchases)
    print(
        "releases",
        len(purchases),
        len(y),
        y.code.nunique(),
        y.before.sum(),
        len(conflict),
        flush=True,
    )
    require((~y.before).all() and conflict.empty, "已知风险未排除")
    return dict(
        pairs=len(purchases),
        total=len(y),
        companies=int(y.code.nunique()),
        same_day=int((y.ann_date == y.entry).sum()),
        late=int((y.ann_date > y.entry).sum()),
        cases=len(conflict),
    )


def exit_time(ac, t, j, k, w, sale):
    r = ac.sells[sale]
    pos = SimpleNamespace(
        j=j,
        k=k,
        w=w,
        bought=t + 1,
        peak=0.0,
        exit=r,
        loss=min(18.0, max(2.0, ac.atr(t, j) * r.atr10 / 10)) if r.atr10 else r.stop,
    )
    pending = False
    signal = ""
    exit_day = ""
    why = ""
    market = ""
    delay = 0
    for d in range(t + 1, ac.a.stop):
        if pending:
            deal = ac.sellable(d, j)
            if deal is not None:
                target, price, market = deal
                exit_day = ac.p.days[d]
                if market == "正常":
                    require(price == ac.p.aopen[d, j] and target == j, "卖出价差异")
                break
            delay += 1
        else:
            why = ac.trigger(pos, d)
            if why:
                pending = True
                signal = ac.p.days[d]
    return signal, exit_day, why, market, delay


def sales(b, frame):
    tic = perf_counter()
    keys = ["signal", "code", "sale"]
    rows = []
    filled = frame[frame.entry.ne("")]
    x = filled.drop_duplicates(keys)
    for i, v in enumerate(x.itertuples()):
        signal, date, why, market, delay = exit_time(
            b.tags, v.t, v.j, v.k, v.wave, v.sale
        )
        rows.append((signal, date, why, market, delay))
        if (i + 1) % 15000 == 0:
            print("exit", i + 1, len(x), round(perf_counter() - tic, 1), flush=True)
    cols = ["due", "settled", "reason", "settlement", "delay"]
    reference = pd.concat(
        [x.reset_index(drop=True), pd.DataFrame(rows, columns=cols)], axis=1
    )
    table(DIR / "sales.parquet", reference)
    joined = filled.merge(reference[keys + cols], on=keys, validate="many_to_one")
    diff = joined[~joined.exit.eq(joined.settled)]
    table(DIR / "differences.csv", diff)
    print("reviewed", len(joined), len(x), len(diff), flush=True)
    require(len(filled) == len(joined) and diff.empty, "卖出时点或覆盖不符")
    return dict(
        exits=len(filled),
        unique_sales=len(x),
        delayed=int(reference.delay.gt(0).sum()),
        held=int(reference.settled.eq("").sum()),
        max_delay=int(reference.delay.max()),
    )


def main():
    init()
    cli = argparse.ArgumentParser()
    cli.add_argument("--forward", default="20261215")
    opt = cli.parse_args()
    with pb.assets(False) as b:
        records = choices(b)
        table(DIR / "candidates.parquet", records)
        u = tickets(b, records)
        table(DIR / "entries.parquet", u)
        summary = releases(records, strict.ROOT / "forward" / opt.forward)
        end = sales(b, records)
        files = [
            "entries.parquet",
            "potential.parquet",
            "sales.parquet",
            "candidates.parquet",
            "notices.csv",
            "conflicts.csv",
            "differences.csv",
        ]
        dump(
            DIR / "audit.json",
            dict(
                **summary,
                **end,
                records=len(records),
                unique_entries=len(u),
                last=opt.forward,
                decisions=u.decision.value_counts().to_dict(),
                files={s: digest(DIR / s) for s in files},
            ),
        )


if __name__ == "__main__":
    main()
