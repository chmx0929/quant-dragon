"""Isolated raw A-share stress data. Nothing in this module computes return statistics or trains."""

from __future__ import annotations
import argparse
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
from time import monotonic, sleep

import pandas as pd

from online.a21337 import provider as src, risk
from .data import ARTIFACTS, read, put, digest

FOLDER = ARTIFACTS / "distant"
FIRST = "20100101"
END = "20161230"
OLD = "20151201"
API = {
    "stk_auction_o": ("ts_code,trade_date,open,vol,amount", 9900),
    "daily": ("ts_code,trade_date,open,high,low,close,pre_close,amount,pct_chg", 6000),
    "daily_basic": ("ts_code,trade_date,total_mv,circ_mv", 6000),
    "adj_factor": ("ts_code,trade_date,adj_factor", 6000),
    "stk_limit": ("ts_code,trade_date,pre_close,up_limit,down_limit", 5800),
    "stock_st": ("ts_code,trade_date", 900),
    "suspend_d": ("ts_code,trade_date,suspend_timing,suspend_type", 4000),
    "share_float": ("ts_code,ann_date,float_date,float_ratio", 5500),
}
TICK = 0.0
GAP = 0.48
LIMIT = Lock()


def pause():
    global TICK
    with LIMIT:
        now = monotonic()
        start = max(now, TICK)
        TICK = start + GAP
    sleep(max(0.0, start - now))


def calendar(pro):
    path = FOLDER / "calendar.json"
    if path.exists():
        return read(path)
    parts = []
    for y in range(2009, 2017):
        start = str(y) + "0101"
        end = str(y) + "1231"
        pause()
        q = src.query(
            pro,
            "trade_cal",
            "cal_date,is_open,pretrade_date",
            exchange="SSE",
            start_date=start,
            end_date=end,
        )
        q = q.sort_values("cal_date")
        assert (
            q.cal_date.tolist() == pd.date_range(start, end).strftime("%Y%m%d").tolist()
        )
        assert q.is_open.isin([0, 1]).all()
        parts.append(q.loc[q.is_open.eq(1)])
    all_days = pd.concat(parts, ignore_index=True)
    assert all_days.pretrade_date[1:].tolist() == all_days.cal_date[:-1].tolist()
    days = all_days.cal_date.tolist()
    assert days[-1] == END and len(days) > 1820
    put(path, days)
    return days


def save(path, df, tag):
    src.atomic(path, df.to_parquet(compression="zstd", index=False))
    put(path.with_suffix(".json"), dict(key=tag, rows=len(df), sha=digest(path)))


def master(pro):
    path = FOLDER / "master.parquet"
    if path.is_file():
        assert read(path.with_suffix(".json"))["sha"] == digest(path)
        return
    data = []
    for state in ("L", "D", "P"):
        pause()
        block = src.query(
            pro,
            "stock_basic",
            "ts_code,list_date,delist_date,market",
            exchange="",
            list_status=state,
            optional=(state == "P"),
        )
        data.append(block.dropna(axis="columns", how="all").assign(status=state))
    m = pd.concat(data, ignore_index=True).fillna("")
    # Use listing and delisting history. Names and current index memberships are excluded.
    m = m[m.ts_code.str.fullmatch(risk.MAIN) & m.list_date.between("19800101", END)]
    assert m.ts_code.is_unique and len(m) > 2000
    save(path, m.sort_values("ts_code"), "main_history")


def periods(first, last, length):
    while first <= last:
        end = min(src.add(first, length - 1), last)
        yield first, end
        first = src.add(end, 1)


def jobs(days, area):
    if area in ("opening", "all"):
        for day in days:
            if day >= FIRST:
                yield "stk_auction_o", day, day
    if area in ("news", "all"):
        for start, _ in periods("20080101", "20141231", 1):
            yield "anns_d", start, start
    if area in ("risk", "all"):
        for key, end, step in [
            ("stock_st", "20151130", 4),
            ("suspend_d", END, 2),
            ("share_float", "20170130", 15),
        ]:
            for a, b in periods(FIRST, end, step):
                yield key, a, b
    if area in ("prices", "all"):
        for day in days:
            if day < FIRST:
                continue
            for field in ("daily", "adj_factor", "stk_limit", "daily_basic"):
                if day < OLD or field == "stk_limit":
                    yield field, day, day


def notice(pro, day):
    fields = "ts_code,ann_date,title,rec_time"
    units = []
    count = 0
    boundary = None
    for _ in range(50):
        pause()
        q = src.query(
            pro, "anns_d", fields, ann_date=day, optional=True, limit=2000, offset=count
        )
        if not len(q) and not count:
            return dict(day=day, rows=0, events=[])
        assert (
            len(q) <= 2000
            and q.ann_date.eq(day).all()
            and q.ts_code.is_monotonic_decreasing
        )
        if boundary is not None:
            assert len(q) > 0 and q.ts_code.iloc[0] == boundary
        if len(q) < 2000:
            units.append(q)
            break
        boundary = q.ts_code.iloc[-1]
        part = q.loc[q.ts_code.ne(boundary)]
        assert len(part)
        units.append(part)
        count += len(part)
    else:
        raise ValueError("公告分页超限")
    df = pd.concat(units, ignore_index=True).fillna("")
    selected = df[
        df.title.str.contains(
            "调查|证监|限售|解禁|立案|处罚|结案|涉嫌|违规|解锁|登记完成|授予完成|监管",
            regex=True,
        )
    ]
    return dict(
        day=day,
        rows=len(df),
        events=[
            list(row)
            for row in selected.itertuples(index=False, name=None)
            if risk.MAIN.fullmatch(row[0])
        ],
    )


def fetch(pro, job):
    name, start, end = job
    if name == "anns_d":
        path = FOLDER / name / (start + ".json")
        if not path.exists():
            put(path, notice(pro, start))
        item = read(path)
        assert item["day"] == start and item["rows"] >= len(item["events"])
        return path, item["rows"]
    path = FOLDER / name / (start + ".parquet")
    key = [name, start, end]
    if path.exists() and path.with_suffix(".json").exists():
        note = read(path.with_suffix(".json"))
        assert note["key"] == key and note["sha"] == digest(path)
        return path, note["rows"]
    fields, cap = API[name]
    terms = (
        dict(trade_date=start)
        if name in ("daily", "adj_factor", "stk_limit", "daily_basic", "stk_auction_o")
        else dict(start_date=start, end_date=end)
    )
    if name == "suspend_d":
        terms.update(suspend_type="S")
    pause()
    df = src.query(pro, name, fields, optional=True, **terms)
    if len(df) >= cap and start < end:
        parts = []
        for x, y in periods(start, end, 1):
            pause()
            extra = dict(suspend_type="S") if name == "suspend_d" else {}
            q = src.query(
                pro, name, fields, optional=True, start_date=x, end_date=y, **extra
            )
            assert len(q) < cap
            parts.append(q)
        df = pd.concat(parts, ignore_index=True)
    else:
        assert len(df) < cap
    if name == "share_float":
        assert df.float_date.between(start, end).all()
    else:
        assert df.trade_date.between(start, end).all()
        if name not in ("stock_st", "suspend_d"):
            assert len(df) > 900 and df.ts_code.is_unique
        if name == "stock_st":
            assert not df.duplicated(["ts_code", "trade_date"]).any()
    save(path, df, key)
    return path, len(df)


def run(area, workers):
    pro = src.client()
    days = calendar(pro)
    master(pro)
    tasks = list(jobs(days, area))
    print("collect", area, len(tasks), GAP, flush=True)
    tic = monotonic()

    def safe(item):
        try:
            path, n = fetch(pro, item)
            return path.relative_to(FOLDER).as_posix(), n, digest(path)
        except Exception as exc:
            return "", item, type(exc).__name__

    done = {}
    failed = []
    consecutive = 0
    with ThreadPoolExecutor(workers) as pool:
        for k in range(0, len(tasks), 60):
            for f, n, h in pool.map(safe, tasks[k : k + 60]):
                if f:
                    done[f] = dict(n=n, sha=h)
                    consecutive = 0
                else:
                    failed.append((n, h))
                    consecutive += 1
                    if len(failed) < 12:
                        print("problem", n, h, flush=True)
            if k % 240 == 0 or failed:
                print(
                    k, len(done), len(failed), round(monotonic() - tic, 1), flush=True
                )
            if consecutive >= 20 or len(failed) > 120:
                break
    put(
        FOLDER / ("source_" + area + ".json"),
        dict(required=len(tasks), completed=len(done), failed=failed, files=done),
    )
    print("end", len(done), len(failed), round(monotonic() - tic, 1), flush=True)
    assert not failed and len(done) == len(tasks)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--gap", type=float, default=0.48)
    p.add_argument("--workers", type=int, default=3)
    p.add_argument(
        "--area", choices=["news", "prices", "risk", "opening", "all"], default="all"
    )
    arg = p.parse_args()
    GAP = arg.gap
    run(arg.area, arg.workers)
