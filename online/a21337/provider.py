"""Tushare 只读数据适配。按交易日落完整报价快照，日历、风险、当日主档强制刷新。"""

from __future__ import annotations
import hashlib
from io import BytesIO
import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
import time
import pandas as pd
from config import a21337 as cfg

ROOT = Path(__file__).resolve().parents[2]
CACHE = ROOT / "data/a21337"
LIVE = ROOT / "data/live/a21337"
SH = timezone(timedelta(hours=8))


class InputError(ValueError):
    """允许直接呈现给操作者的输入错误。"""


def check(test, note):
    if not test:
        raise InputError(note)


def date(value):
    try:
        d = datetime.strptime(value, "%Y%m%d")
        check(len(value) == 8 and value.isdigit(), "日期格式应为 YYYYMMDD")
        return d
    except (ValueError, TypeError):
        raise InputError("日期格式应为 YYYYMMDD") from None


def add(day, n):
    return (date(day) + timedelta(days=n)).strftime("%Y%m%d")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def atomic(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("wb", dir=path.parent, delete=False, suffix=".tmp") as out:
        temp = Path(out.name)
        out.write(value)
        out.flush()
        os.fsync(out.fileno())
    try:
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def store(path, record):
    atomic(
        path,
        (
            json.dumps(record, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
        ).encode("utf8"),
    )


def halted_at(timings, time):
    """按秒比较半开停牌区间。9:30、09:30 和 09:30:00 必须得到相同结果。"""

    def seconds(text):
        match = re.fullmatch(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", text.strip())
        check(match, "停牌时点格式异常")
        hour, minute, second = map(int, match.groups("0"))
        check(hour < 24 and minute < 60 and second < 60, "停牌时点越界")
        return (hour * 60 + minute) * 60 + second

    now = seconds(time)
    for timing in timings:
        if not timing or not timing.strip():
            return True
        for interval in timing.replace("，", ",").split(","):
            start, sep, end = interval.partition("-")
            check(sep, "停牌时段缺少起止时间")
            left, right = seconds(start), seconds(end)
            check(left < right, "停牌区间为空或逆序")
            if left <= now < right:
                return True
    return False


def client():
    import tushare as ts
    from config.settings import tushare_token

    return ts.pro_api(tushare_token(), timeout=25)


def query(pro, name, fields, *, optional=False, **opts):
    for attempt in range(3):
        try:
            q = getattr(pro, name)(fields=fields, **opts)
            if isinstance(q, pd.DataFrame) and (not q.empty or optional):
                if q.empty and optional and not len(q.columns):
                    q = pd.DataFrame(columns=fields.split(","))
                check(set(fields.split(",")) <= set(q.columns), f"{name} 字段不完整")
                return q[fields.split(",")].copy()
        except InputError:
            raise
        except Exception:
            pass
        if attempt != 2:
            time.sleep(1 + attempt * 2)
    raise InputError(f"{name} 未就绪，无法确认完整数据")


def calendar(pro, day):
    # 工作日、节假日和下一次开盘均取同一份实际交易日历。
    start, stop = add(day, -365), add(day, 35)
    q = query(
        pro,
        "trade_cal",
        "cal_date,is_open,pretrade_date",
        exchange="SSE",
        start_date=start,
        end_date=stop,
    )
    q = q.sort_values("cal_date")
    check(
        q.cal_date.tolist() == pd.date_range(start, stop).strftime("%Y%m%d").tolist()
        and q.is_open.isin((0, 1)).all(),
        "交易日历缺口或重复",
    )
    days = q[q.is_open == 1]
    if day not in set(days.cal_date):
        return None
    hist = days[days.cal_date <= day].cal_date.tolist()
    ahead = days[days.cal_date > day].cal_date.tolist()
    check(
        len(hist) >= cfg.HISTORY_DAYS + cfg.LISTED_MIN_DAYS and ahead,
        "日历预热或次日缺失",
    )
    check(
        days.pretrade_date.iloc[1:].tolist() == days.cal_date.iloc[:-1].tolist(),
        "交易日历前后不连续",
    )
    return dict(day=day, previous=hist[-2], next=ahead[0], sessions=hist)


def master(pro, day):
    fields = "ts_code,name,market,list_date,delist_date"
    data = [
        query(
            pro,
            "stock_basic",
            fields,
            exchange="",
            list_status=status,
            optional=status == "P",
        )
        for status in ("L", "D", "P")
    ]
    check(len(data[0]) >= 4500 and len(data[0]) < 6000, "上市证券主档覆盖异常")
    q = pd.concat(data, ignore_index=True).fillna("")
    q = q.loc[
        q.market.eq("主板")
        & q.ts_code.str.match(r"^(?:60[0135]\d{3}\.SH|00[0123]\d{3}\.SZ)$")
        & q.list_date.le(day)
        & (q.delist_date.eq("") | q.delist_date.gt(add(day, -210)))
    ]
    check(
        q.ts_code.is_unique
        and len(q) >= 2800
        and q.list_date.str.fullmatch(r"\d{8}").all()
        and q.name.ne("").all(),
        "主板证券主档缺失或重复",
    )
    return q.set_index("ts_code").sort_index()


SCHEMA = {
    "daily": "ts_code,trade_date,open,high,low,close,pre_close,amount,pct_chg",
    "adj_factor": "ts_code,trade_date,adj_factor",
    "stk_limit": "ts_code,trade_date,up_limit,down_limit",
    "stock_st": "ts_code,trade_date",
    "suspend_d": "ts_code,trade_date,suspend_timing,suspend_type",
    "limit_list_d": "ts_code,trade_date,limit,limit_times",
}


def one_day(pro, day, key, *, optional=False):
    q = query(
        pro,
        key,
        SCHEMA[key],
        trade_date=day,
        optional=optional,
        **({"suspend_type": "S"} if key == "suspend_d" else {}),
    )
    check(q.trade_date.eq(day).all(), f"{day} {key} 日期不符")
    if key in ("daily", "adj_factor", "stk_limit"):
        check(
            4500 <= len(q) < (5800 if key == "stk_limit" else 6000)
            and q.ts_code.is_unique,
            f"{day} {key} 证券重复或全市数据不全",
        )
    if key == "stock_st":
        check(0 < len(q) < 900, "当日 ST 清单缺失或截断")
    if key == "limit_list_d":
        check(
            0 < len(q) < 2200 and not q.duplicated(["ts_code", "limit"]).any(),
            "涨跌停清单异常",
        )
    return q.drop(columns=["trade_date"]).set_index("ts_code")


def day_frame(pro, day):
    daily = one_day(pro, day, "daily")
    adj = one_day(pro, day, "adj_factor")
    bounds = one_day(pro, day, "stk_limit")
    special = one_day(pro, day, "stock_st")
    suspended = one_day(pro, day, "suspend_d", optional=True)
    # 保留停牌股及没有报价的风险名单，不能用前值充作当日价格。
    frame = daily.join(adj, how="outer").join(bounds, how="outer")
    frame["st"] = frame.index.isin(special.index)
    halt = set()
    for code, part in suspended.groupby(level=0):
        times = part.suspend_timing.fillna("").astype(str).tolist()
        # 德邦股份 2026-010 复牌公告证实 1 月 9 日午间起停牌。接口把跨日终点
        # 压在同一字符串里，仅纠正这份历史原材料，不放行其他逆序或盘前异常。
        if (day, code, times) == ("20260109", "603056.SH", ["13:00-9:30"]):
            check(code in daily.index, "德邦午后停牌缺少当日上午日线")
            times = ["13:00-15:00"]
        if halted_at(times, "09:30"):
            halt.add(code)
    frame["halted"] = frame.index.isin(halt)
    frame["day"] = day
    check(daily.index.isin(adj.index).all(), f"{day} 成交股票缺复权因子")
    return frame.sort_index()


def quote(pro, day, cache=CACHE, *, fresh=False, expected=None):
    date(day)
    path = cache / "quotes" / (day + ".parquet")
    index = path.with_suffix(".json")
    check(expected is None or not fresh, "已封存的历史行情不能刷新")
    if not fresh and (expected is not None or index.exists() or path.exists()):
        check(index.is_file() and path.is_file(), day + " 历史报价或索引缺失，不可覆盖")
        meta = json.loads(index.read_bytes())
        raw = path.read_bytes()
        actual = hashlib.sha256(raw).hexdigest()
        check(
            meta["day"] == day
            and meta["sha256"] == actual
            and (expected is None or expected == actual),
            day + " 报价与索引或封存摘要不符",
        )
        # 只解析核对过的这份字节，不能校验后再打开一个可能已经变化的文件。
        frame = pd.read_parquet(BytesIO(raw))
        check(
            len(frame) == meta["rows"]
            and frame.day.eq(day).all()
            and frame.index.is_unique
            and frame.close.count() >= 4500,
            day + " 报价日期、行数或覆盖异常",
        )
        return frame
    check(pro is not None, day + " 离线回放缺少原始报价")
    frame = day_frame(pro, day)
    atomic(path, frame.to_parquet(index=True, compression="zstd"))
    store(
        index,
        dict(
            day=day,
            rows=len(frame),
            sha256=digest(path),
            fetched=datetime.now(SH).isoformat(),
        ),
    )
    return frame


def sentiment(raw, limits):
    positive = int((raw.pct_chg > 0).sum())
    negative = int((raw.pct_chg < 0).sum())
    check(positive + negative > 0, "全市涨跌分母为空")
    up = limits[limits.limit.eq("U")]
    count = int(up.index.nunique())
    broken = int(limits[limits.limit.eq("Z")].index.nunique())
    highest = int(up.limit_times.fillna(1).max()) if count else 0

    def norm(x, lo, hi):
        return min(100.0, max(0.0, (x - lo) / (hi - lo) * 100.0))

    parts = [
        (norm(positive / (positive + negative), 0.3, 0.7), 0.40),
        (norm(count, 10, 110), 0.25),
    ]
    if count + broken:
        parts.append((norm(count / (count + broken), 0.35, 0.90), 0.2))
    if highest:
        parts.append((norm(highest, 1, 8), 0.15))
    score = round(sum(x * w for x, w in parts) / sum(w for x, w in parts))
    return dict(
        sentiment=score,
        limit_up=count,
        broken=broken,
        highest=highest,
        positive=positive,
        negative=negative,
    )


def history(pro, cal, cache=CACHE, *, pinned, fresh=True):
    """收盘只获取今天的数据。其余窗口逐日匹配前次封存，回放则全部匹配原档。"""
    days = cal["sessions"][-cfg.HISTORY_DAYS :]
    historical = days[:-1] if fresh else days
    check(
        len(days) == cfg.HISTORY_DAYS
        and days == sorted(set(days))
        and days[-1] == cal["day"]
        and sorted(pinned) == historical,
        "封存报价日期与交易日历不符",
    )
    raw = {}
    for d in historical:
        check(
            isinstance(pinned[d], str) and len(pinned[d]) == 64, d + " 缺封存行情摘要"
        )
        raw[d] = quote(None, d, cache, expected=pinned[d])
    if fresh:
        raw[days[-1]] = quote(pro, days[-1], cache, fresh=True)
    return raw
