"""外部逐笔来源交叉核对市场指数、同花顺概念曲线、涨停炸板与线上情绪。"""

from concurrent.futures import ThreadPoolExecutor
from time import perf_counter
import json
import numpy as np
import pandas as pd
from scripts.sentiment_daily import score_of
from ..settings import OUT, START, END, require
from ..peers import load_panel
from . import reviewed, vintage, inputs
from .common import ROOT, init, dump, digest, table

DIR = reviewed.DEST / "external_prices"


def index(task):
    name, code, start = task
    args = dict(ts_code=code, start_date=start, end_date=END)
    path = DIR / name / (code + ".parquet")
    if path.exists():
        meta = json.loads(path.with_suffix(".json").read_bytes())
        require(
            meta["args"] == args and digest(path) == meta["sha"], "独立指数缓存变化"
        )
        z = pd.read_parquet(path)
    else:
        z = vintage.page(name, code, args)
        require(
            len(z) > 0
            and z.ts_code.eq(code).all()
            and z.trade_date.between(start, END).all()
            and z.trade_date.is_unique
            and z.close.gt(0).all(),
            "历史曲线错位 " + code,
        )
        table(path, z)
        dump(path.with_suffix(".json"), dict(args=args, sha=digest(path), n=len(z)))
    return z.set_index("trade_date").close


def prices(p):
    menu = pd.read_csv(ROOT / "features/dates.csv", dtype=str)
    days = p.days[: p.pos[END] + 1]
    old = np.load(OUT / "concept_close.npy")
    require(
        old.shape == (len(days), len(menu))
        and menu.k.astype(int).tolist() == list(range(323)),
        "指数对照列",
    )
    job = [("index_daily", "000001.SH", days[0])]
    job.extend(
        [("ths_daily", x.code, max(x.listed, days[0])) for x in menu.itertuples()]
    )
    with ThreadPoolExecutor(4) as ex:
        data = []
        for i, z in enumerate(ex.map(index, job), 1):
            data.append(z.reindex(days).to_numpy())
            if not i % 50:
                print("index", i, flush=True)
    raw = np.stack(data, axis=1)
    initial = np.column_stack((p.index[: len(days)], old))
    eq = np.isclose(initial, raw, rtol=0, atol=1e-7, equal_nan=True)
    i, k = np.where(~eq)
    records = pd.DataFrame(
        dict(
            day=np.asarray(days)[i],
            code=np.asarray([x[1] for x in job])[k],
            local=initial[i, k],
            external=raw[i, k],
        )
    )
    table(DIR / "price_diff.csv", records)
    np.save(DIR / "audit_prices.npy", raw)
    return dict(
        index_days=len(days),
        concept_values=int(np.isfinite(raw[:, 1:]).sum()),
        since_launch=int((~eq[:, 1:]).sum()),
        shanghai=int((~eq[:, 0]).sum()),
        changed=len(records),
        hash=digest(DIR / "audit_prices.npy"),
    )


def archived(task):
    name, start, end, field = task
    path = DIR / name / (start + ".parquet")
    if path.exists():
        meta = json.loads(path.with_suffix(".json").read_bytes())
        require(meta["end"] == end and meta["sha"] == digest(path), "行情片段变化")
        z = pd.read_parquet(path)
    else:
        vintage.throttle()
        z = inputs.query(
            "limit_list_d",
            start_date=start,
            end_date=end,
            limit_type=field,
            fields="trade_date,ts_code,limit,limit_times",
        )
        if len(z) >= 2400:
            days = pd.date_range(start, end)
            require(len(days) > 1, "单日单方向数据疑似截断 " + start + field)
            i = len(days) // 2
            return pd.concat(
                [
                    archived(
                        (name + "_a", start, days[i - 1].strftime("%Y%m%d"), field)
                    ),
                    archived((name + "_b", days[i].strftime("%Y%m%d"), end, field)),
                ],
                ignore_index=True,
            )
        require(not len(z) or z.limit.eq(field).all(), "涨停类别不符")
        table(path, z)
        dump(path.with_suffix(".json"), dict(end=end, n=len(z), sha=digest(path)))
    return z


def counts(p):
    days = p.days[p.pos[START] : p.pos[END] + 1]
    # 大量跌停可使全量接口一天即超上限，只需要 U、Z 两种。未截断的小段可以复用。
    covered = set()
    tasks = []
    for file in sorted((DIR / "limits/quotes").glob("*.json")):
        end = json.loads(file.read_bytes())["end"]
        tasks.append(("limits/quotes", file.stem, end, None))
        covered.update(d.strftime("%Y%m%d") for d in pd.date_range(file.stem, end))
    for start, end in vintage.intervals(START, END, 8):
        missing = [d for d in days if start <= d <= end and d not in covered]
        if missing:
            require(
                not any(missing[0] <= d <= missing[-1] for d in covered), "分段重叠"
            )
            tasks.extend(
                ("limits/" + field, missing[0], missing[-1], field)
                for field in ("U", "Z")
            )
    with ThreadPoolExecutor(4) as ex:
        parts = list(ex.map(archived, tasks))
    records = pd.concat([part for part in parts if len(part)], ignore_index=True)
    records = records[records.limit.isin(["U", "Z"])]
    require(
        set(records.trade_date) == set(days)
        and not records.duplicated(["trade_date", "ts_code", "limit"]).any(),
        "逐日涨停数据缺口",
    )
    by = dict(tuple(records.groupby("trade_date")))
    details = []
    for day in days:
        x = by[day]
        path = reviewed.DEST / "spot/daily" / (day + ".parquet")
        require(
            digest(path)
            == json.loads(path.with_suffix(".json").read_bytes())["sha256"],
            "日线缓存发生变化",
        )
        q = pd.read_parquet(path, columns=["pct_chg"]).pct_chg
        adv, dec = int((q > 0).sum()), int((q < 0).sum())
        lim = x[x.limit.eq("U")]
        fails = int(x.limit.eq("Z").sum())
        high = int(lim.limit_times.fillna(1).max()) if len(lim) else 0
        score = score_of(adv, dec, len(lim), fails, high)[0]
        details.append(
            dict(
                day=day,
                up=adv,
                down=dec,
                external_score=score,
                external_count=len(lim),
                broken=fails,
                board=high,
            )
        )
    comp = pd.read_csv(ROOT / "features/market.csv", dtype={"day": str})[
        ["day", "score", "count"]
    ].merge(pd.DataFrame(details), on="day", how="left", validate="1:1")
    require(comp.notna().all().all() and len(comp) == len(days), "逐日情绪缺口")
    diff = comp[
        (comp.score != comp.external_score) | (comp["count"] != comp.external_count)
    ]
    table(DIR / "state.csv", comp)
    table(DIR / "state_diff.csv", diff)
    return dict(
        days=len(days),
        input=len(records),
        up=int(records.limit.eq("U").sum()),
        broken=int(records.limit.eq("Z").sum()),
        changed=len(diff),
        hash=digest(DIR / "state.csv"),
    )


def main():
    init()
    begin = perf_counter()
    p, _ = load_panel()
    sentiment = counts(p)
    dump(DIR / "sentiment.json", sentiment)
    print(sentiment, flush=True)
    value = prices(p)
    dump(DIR / "prices.json", value)
    print(value, round(perf_counter() - begin, 1), flush=True)


if __name__ == "__main__":
    main()
