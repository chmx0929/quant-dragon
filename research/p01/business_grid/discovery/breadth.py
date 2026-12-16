"""补全有来源的涨停和炸板。对缺档交易日，单列日线重建口径和误差。"""

from concurrent.futures import ThreadPoolExecutor
from time import perf_counter
import pandas as pd

import json
from scripts.sentiment_daily import score_of
from . import inputs, prior_input as pi, vintage
from .common import init, table, dump, digest
from ..settings import require

DIR = pi.DIR / "breadth"
OFFICIAL = "20200101"


def query(interval):
    a, b = interval
    path = DIR / "quotes" / (a + ".parquet")
    if path.exists():
        meta = json.loads(path.with_suffix(".json").read_bytes())
        require(meta["end"] == b and meta["sha"] == digest(path), "历史涨停缓存变化")
        return pd.read_parquet(path)
    vintage.throttle()
    z = inputs.query(
        "limit_list_d",
        start_date=a,
        end_date=b,
        fields="trade_date,ts_code,limit,limit_times",
    )
    if len(z) >= 2400:
        days = pd.date_range(a, b)
        require(len(days) > 1, "涨停单日疑似截断")
        i = len(days) // 2
        return pd.concat(
            [
                query((a, days[i - 1].strftime("%Y%m%d"))),
                query((days[i].strftime("%Y%m%d"), b)),
            ],
            ignore_index=True,
        )
    if len(z):
        require(
            z.trade_date.between(a, b).all()
            and not z.duplicated(["trade_date", "ts_code", "limit"]).any(),
            "涨停越界或重复",
        )
    table(path, z)
    dump(path.with_suffix(".json"), dict(end=b, n=len(z), sha=digest(path)))
    return z


def daily(day):
    frame = pd.read_parquet(
        vintage.SRC / f"daily/{day}.parquet",
        columns=["ts_code", "high", "close", "pct_chg"],
    )
    limits = pd.read_parquet(
        vintage.SRC / f"stk_limit/{day}.parquet", columns=["ts_code", "up_limit"]
    )
    return frame.merge(limits, on="ts_code", how="left", validate="one_to_one")


def calculate(days, raw):
    tick = perf_counter()
    st = pi.read_parts("stock_st").groupby("trade_date").ts_code.agg(set).to_dict()
    previous = {}
    info = []
    confirmed = {d: f for d, f in raw.groupby("trade_date")}
    for n, day in enumerate(days):
        q = daily(day)
        advance = int(q.pct_chg.gt(0).sum())
        fall = int(q.pct_chg.lt(0).sum())
        live = (~q.ts_code.isin(st.get(day, set()))) & q.up_limit.gt(0)
        lock = set(q.ts_code[live & q.close.eq(q.up_limit)])
        failed = set(q.ts_code[live & q.high.eq(q.up_limit) & q.close.lt(q.up_limit)])
        previous = {k: previous.get(k, 0) + 1 for k in lock}
        board = max(previous.values(), default=0)
        approximate = score_of(advance, fall, len(lock), len(failed), board)[0]
        if day < pi.FIRST:
            continue
        row = dict(
            day=day,
            up=advance,
            down=fall,
            derived_count=len(lock),
            derived_broken=len(failed),
            derived_board=board,
            derived_score=approximate,
        )
        if day in confirmed:
            x = confirmed[day]
            complete = x[x.limit.eq("U")]
            broken = set(x.loc[x.limit.eq("Z"), "ts_code"])
            actual = set(complete.ts_code)
            high = int(complete.limit_times.fillna(1).max()) if len(complete) else 0
            score = score_of(advance, fall, len(actual), len(broken), high)[0]
            row.update(
                official_count=len(actual),
                official_broken=len(broken),
                official_board=high,
                official_score=score,
                count_mismatch=len(actual ^ lock),
                broken_mismatch=len(broken ^ failed),
            )
        use = day in confirmed and day >= OFFICIAL
        row["source"] = "limit_list_d" if use else "daily"
        row["score"] = row["official_score"] if use else approximate
        row["count"] = row["official_count"] if use else len(lock)
        info.append(row)
        if n % 300 == 0:
            print(day, n, round(perf_counter() - tick, 2), flush=True)
    z = pd.DataFrame(info)
    ref = z[z.source.eq("limit_list_d")]
    require(len(ref) > 400 and len(z) == 1217, "早期涨停覆盖异常")
    table(DIR / "daily.csv", z)
    tests = []
    for s, c in [(40, 50), (50, 50), (50, 80), (70, 80), (96, 0)]:
        before = (ref.derived_score >= s) & (ref.derived_count >= c)
        after = (ref.official_score >= s) & (ref.official_count >= c)
        tests.append(
            dict(
                score=s, count=c, overlap=len(ref), changed=int((before != after).sum())
            )
        )
    table(DIR / "compare.csv", pd.DataFrame(tests))
    diff = dict(
        first=raw.trade_date.min(),
        official=len(ref),
        reconstructed=len(z) - len(ref),
        score_unequal=int((ref.score != ref.derived_score).sum()),
        count_unequal=int((ref["count"] != ref.derived_count).sum()),
        checks=tests,
        sha=digest(DIR / "daily.csv"),
    )
    dump(DIR / "summary.json", diff)
    print(diff, flush=True)


def main():
    init()
    intervals = list(vintage.intervals("20170101", pi.LAST, 6))
    with ThreadPoolExecutor(max_workers=3) as ex:
        pieces = []
        for i, chunk in enumerate(ex.map(query, intervals), 1):
            if len(chunk):
                pieces.append(chunk)
            if i % 50 == 0:
                print("breadth", i, len(intervals), len(pieces), flush=True)
    obs = pd.concat(pieces, ignore_index=True)
    table(DIR / "events.parquet", obs)
    calculate(pi.calendar().trade_date, obs)


if __name__ == "__main__":
    main()
