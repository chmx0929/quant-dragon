"""交易日历和收盘数据验收。联网刷新只供正式收盘任务，预检可以只读地比对供应商。"""

from __future__ import annotations

from datetime import datetime, timedelta
import math
import time
from zoneinfo import ZoneInfo

import numpy as np

from config import roles_online as rule
from datahub import v7_pit
from datahub.pickle_io import write_pickle
from engine import v7_universe, v7_members
from .roles_data import DATA, BOUNDS, read

SH = ZoneInfo("Asia/Shanghai")


def session(pro, day):
    """只信交易所日历。不得用星期几或最近有行情的日期猜测基准日。"""
    start = datetime.strptime(day, "%Y%m%d")
    end = (start + timedelta(days=35)).strftime("%Y%m%d")
    frame = pro.trade_cal(exchange="SSE", start_date=day, end_date=end)
    if frame is None or frame.empty or frame.cal_date.duplicated().any():
        raise ValueError("交易日历未就绪或日期重复")
    today = frame[frame.cal_date.astype(str) == day]
    if len(today) != 1:
        raise ValueError(f"交易日历缺 {day}")
    row = today.iloc[0]
    if int(row.is_open) == 0:
        return None
    prev = str(row.pretrade_date)
    if int(row.is_open) != 1 or len(prev) != 8 or not prev.isdigit() or prev >= day:
        raise ValueError("交易日历的上一交易日异常")
    forward = []
    last = day
    for future in sorted(frame.itertuples(), key=lambda x: str(x.cal_date)):
        date = str(future.cal_date)
        if date <= day:
            continue
        if (
            len(date) != 8
            or not date.isdigit()
            or date > end
            or int(future.is_open) not in (0, 1)
        ):
            raise ValueError("交易日历的后续日期或开市标记异常")
        if int(future.is_open):
            if str(future.pretrade_date) != last:
                raise ValueError("交易日历不连续，无法核对开盘日")
            forward.append(date)
            last = date
    return dict(day=day, previous=prev, upcoming=forward)


def frame_ok(frame, day, label, *, allow_empty=False, unique=True):
    if frame is None or (frame.empty and not allow_empty):
        raise ValueError(f"{day} {label}未就绪")
    if not frame.empty and (
        set(frame.trade_date.astype(str)) != {day}
        or (unique and frame.ts_code.duplicated().any())
    ):
        raise ValueError(f"{day} {label}日期不符或证券重复")
    return frame


def fetch_limits(pro, day):
    """涨跌停接口包含基金等额外证券，不能假设单次响应覆盖全市场。"""
    limits = {}
    for offset in range(0, 100_000, 5000):
        frame = frame_ok(
            pro.stk_limit(
                trade_date=day,
                limit=5000,
                offset=offset,
                fields="trade_date,ts_code,up_limit,down_limit",
            ),
            day,
            "官方边界",
            allow_empty=offset > 0,
        )
        for r in frame.itertuples():
            if r.ts_code in limits:
                raise ValueError("官方边界出现重复证券")
            limits[r.ts_code] = (float(r.up_limit), float(r.down_limit))
        if len(frame) < 5000:
            return limits
    raise ValueError("官方边界响应可能被截断")


def fetch_close(pro, day):
    """仅查询公开市场数据，先在内存核对，禁止用历史持仓或旧表补齐缺口。"""
    daily = frame_ok(pro.daily(trade_date=day), day, "收盘价")
    basic = frame_ok(
        pro.daily_basic(
            trade_date=day,
            fields="trade_date,ts_code,total_mv,circ_mv,turnover_rate,volume_ratio,pe_ttm,pb",
        ),
        day,
        "市值",
    )
    factor = frame_ok(pro.adj_factor(trade_date=day), day, "复权因子")
    st = frame_ok(
        pro.stock_st(trade_date=day, fields="trade_date,ts_code"), day, "风险警示名单"
    )
    stops = frame_ok(
        pro.suspend_d(
            trade_date=day,
            suspend_type="S",
            fields="ts_code,trade_date,suspend_type,suspend_timing",
        ),
        day,
        "停牌",
        allow_empty=True,
        unique=False,
    )
    limits = fetch_limits(pro, day)
    active = set(daily.ts_code)
    if (
        len(st) >= 1000
        or len(active) < 4000
        or active != set(basic.ts_code)
        or not active <= set(factor.ts_code)
    ):
        raise ValueError("全市场日线与市值、因子或风险警示截面未对齐")
    if not (np.isfinite(basic.total_mv) & (basic.total_mv > 0)).all():
        raise ValueError("存在无效总市值")
    # 各类型独立查询，空响应与未发布不能混淆。
    pools = {}
    for kind in ("U", "Z", "D"):
        frame = frame_ok(
            pro.limit_list_d(trade_date=day, limit_type=kind),
            day,
            kind + " 价格池",
            allow_empty=True,
        )
        if not frame.empty and (
            set(frame["limit"]) != {kind} or not set(frame.ts_code) <= active
        ):
            raise ValueError(f"{day} {kind} 池存在异类或无行情记录")
        pools[kind] = frame.replace({np.nan: None}).to_dict("records")
    if not pools["U"] and not pools["D"] and not pools["Z"]:
        raise ValueError("涨停、跌停和炸板池均空，先核查数据发布状态")
    return dict(
        daily=daily.set_index("ts_code").to_dict("index"),
        basic=basic.set_index("ts_code").drop(columns="trade_date").to_dict("index"),
        factor=dict(zip(factor.ts_code, factor.adj_factor, strict=True)),
        limits=limits,
        st=set(st.ts_code),
        stops={
            r.ts_code
            for r in stops.itertuples()
            if r.suspend_type == "S" and not r.suspend_timing
        },
        pools=pools,
    )


def check_close(day, inputs, master):
    """用主表、当日停牌与 ST 名单交叉查缺股。只在数据齐全后进入建库。"""
    prices, limits = inputs["daily"], inputs["limits"]
    if master["through"] < day or prices.keys() - master["stocks"].keys():
        raise ValueError("证券资格表过期或缺少当日报价证券")
    for code, (board, listed, retired) in master["stocks"].items():
        if (
            board != "主板"
            or not listed
            or listed > day
            or (retired and retired <= day)
        ):
            continue
        if code not in prices:
            if code not in inputs["stops"] and v7_universe.eligible(master, code, day):
                raise ValueError(f"{day} {code} 无日线且无全天停牌记录")
            continue
        name = v7_universe.stock_name(master, code, day)
        if not name or (
            code in inputs["st"] and v7_universe.eligible(master, code, day)
        ):
            raise ValueError(f"{day} {code} 风险警示或生效名称不一致")
        row = prices[code]
        hi, lo = limits.get(code, (None, None))
        values = [hi, lo, inputs["factor"].get(code)] + [
            row[k] for k in ("open", "high", "low", "close", "amount", "pre_close")
        ]
        if (
            any(x is None or not math.isfinite(x) or x <= 0 for x in values)
            or not lo < hi
            or not lo - 1e-8 <= row["low"] <= min(row["open"], row["close"])
            or not max(row["open"], row["close"]) <= row["high"] <= hi + 1e-8
        ):
            raise ValueError(f"{day} {code} 价格、限价或复权因子异常")


def validate_panel(p, inputs, cal):
    day = cal["day"]
    if p.days[-2:] != [cal["previous"], day] or p.counts[day] != len(inputs["daily"]):
        raise ValueError("日线交易日或数量与官方收盘不符")
    for c, j in p.col.items():
        row = inputs["daily"].get(c)
        if row is None:
            if np.isfinite(p.close[-1, j]):
                raise ValueError(f"{day} 停牌证券 {c} 存在额外报价")
            continue
        actual = (
            p.open[-1, j],
            p.close[-1, j],
            p.pre_close[-1, j],
            p.pct[-1, j],
            p.amount[-1, j],
            p.factor[-1, j],
        )
        official = (
            row["open"],
            row["close"],
            row["pre_close"],
            row["pct_chg"],
            row["amount"],
            inputs["factor"][c],
        )
        if not np.allclose(actual, official, rtol=0, atol=1e-8):
            raise ValueError(f"{day} {c} 本地缓存与收盘行情不一致")


def refresh_concepts(pro, days):
    """只在既有 P01 概念行情后追加交易日，不按今天的概念重选旧日样本。"""
    path = DATA / "ths/concept_daily.pkl"
    data = read(path)
    latest = max(max(x["dates"]) for x in data.values())
    for day in days:
        if day <= latest:
            continue
        frame = frame_ok(
            pro.ths_daily(
                trade_date=day, fields="trade_date,ts_code,close,pct_change,amount"
            ),
            day,
            "概念日线",
        )
        quotes = frame.set_index("ts_code").to_dict("index")
        for row in data.values():
            quote = quotes.get(row["code"])
            if not quote:
                if row["dates"][-1] == latest:
                    raise ValueError(f"{day} 活跃概念 {row['code']} 缺报价")
                continue
            for field, source in (
                ("close", "close"),
                ("pct", "pct_change"),
                ("amount", "amount"),
            ):
                # 旧目录中涨幅和金额可能是空列，不按新接口补写一条短序列。
                if row.get(field):
                    if (
                        len(row[field]) != len(row["dates"])
                        or quote.get(source) is None
                    ):
                        raise ValueError(
                            f"{day} 概念 {row['code']} 的 {field} 字段无法对齐"
                        )
                    x = float(quote[source])
                    if not math.isfinite(x) or (field == "close" and x <= 0):
                        raise ValueError(f"{day} 概念行情字段不完整")
                    row[field].append(x)
            row["dates"].append(day)
        latest = day
    if latest != days[-1]:
        raise ValueError("概念日线末日异常")
    write_pickle(path, data)


def ready(load, name, log, *, delays=(15, 45, 90)):
    """处理供应商发布延迟。失败后清除本进程的响应缓存，最后一次仍失败则阻止发布。"""
    from datahub.rate_limit import clear_cache

    for wait in delays:
        try:
            return load()
        except (ValueError, TimeoutError, ConnectionError, RuntimeError) as exc:
            log(f"[角色] {name} 暂不可用（{type(exc).__name__}），{wait} 秒后再次核验")
            time.sleep(wait)
            clear_cache()
    return load()


def sync_close(pro, cal, inputs, log):
    """正式日更。沿用市场缓存命名和复权流程，不删旧分区，今日角色仍不参加今日选股。"""
    from . import quant_v7 as q
    from scripts.sentiment_daily import compute

    day = cal["day"]
    now = datetime.now(SH)
    if day != now.strftime("%Y%m%d") or now.strftime("%H:%M:%S") < rule.CUTOFF:
        raise ValueError("只能在当日 20:00 取得完整行情后刷新角色")
    # 主表取到后先在内存验收，拒绝用不完整名称表覆盖原文件。
    master = v7_universe._snapshot(pro, day)
    check_close(day, inputs, master)
    v7_universe.CACHE.parent.mkdir(parents=True, exist_ok=True)
    write_pickle(v7_universe.CACHE, master)
    if q._run_fetch("refresh_market_daily.py", 900, log):
        raise RuntimeError("日线与复权刷新失败")
    if q._index_latest_date() < day and q._run_fetch("fetch_sse_daily.py", 300, log):
        raise RuntimeError("上证指数刷新失败")
    if q._pkl_latest_date(q.ETF_PKL) < day and q._run_fetch(
        "fetch_industry_etf.py", 1500, log
    ):
        raise RuntimeError("行业 ETF 刷新失败")
    index = read(DATA / "index/sse_daily.pkl")
    if day not in index or any(v["dates"][-1] != day for v in read(q.ETF_PKL).values()):
        raise ValueError("上证或行业 ETF 收盘未就绪")
    refresh_concepts(pro, sorted(d for d in index if d <= day))
    BOUNDS.mkdir(parents=True, exist_ok=True)
    (DATA / "alt").mkdir(parents=True, exist_ok=True)
    write_pickle(BOUNDS / f"limits_{day}.pkl", inputs["limits"])
    write_pickle(DATA / "alt" / f"basic_daily_{day}.pkl", {day: inputs["basic"]})
    for kind, suffix in (("U", ""), ("Z", "_z"), ("D", "_d")):
        path = DATA / "limit" / f"limit_list{suffix}.pkl"
        old = read(path)
        old[day] = inputs["pools"][kind]
        write_pickle(path, old)
    value = compute(
        day,
        {day: inputs["daily"]},
        {day: inputs["pools"]["U"]},
        {day: inputs["pools"]["Z"]},
    )
    path = DATA / "sentiment/series.pkl"
    scores = read(path)
    scores[day] = value["score"]
    write_pickle(path, scores)
    from scripts.sentiment_daily import OUT
    from .exit_v7 import _atomic_json

    _atomic_json(OUT, value)
    ready(lambda: v7_pit.fetch_fine(pro, day), "当日行业", log)
    v7_pit.capture_proxies()
    v7_members.capture_today()
    log(f"[角色] {day} 收盘截面已更新，成员和映射按 {rule.CUTOFF} 截止")


def check_market(m, cal):
    """严格核对生产需要的输入。旧的已观测名单可用，缺少证据不能用当前静态表。"""
    day = cal["day"]
    f = m.features(day)
    if m.scores.get(cal["previous"]) is None:
        raise ValueError("上一个交易日情绪缺失")
    if f["sector"]["industry_doc"].get("effective") != day:
        raise ValueError("当日行业数据不完整")
    if not f["stamp"] or not f["sector"]["etf_as_of"]:
        raise ValueError("缺少 20:00 前的概念成员或 ETF 映射")
    if m.p.days[-2:] != [cal["previous"], day] or m.p.counts[day] != len(f["mv"]):
        raise ValueError("交易日或市值覆盖未对齐")
    for code in set(f["sector"]["mapping"].values()):
        if code not in m.sectors.funds or not np.isfinite(
            m.sectors.funds[code][1][0][-1]
        ):
            raise ValueError(f"已观测 ETF {code} 未覆盖当日")
    if not m.concepts or any(
        np.isfinite(x[-2]) and not np.isfinite(x[-1]) for x in m.concepts.values()
    ):
        raise ValueError("活跃概念缺当日收盘价")
