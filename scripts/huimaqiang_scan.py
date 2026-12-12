#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""H01 尾盘回马枪纸面信号，独立于 P01。

默认 live 读取交易日历，有候选时在 14:46 至 14:50 窗口等待 14:50:05 并验证腾讯报价。
replay 完全离线，使用原始日线和截至 14:50 的分钟线，不看当日收盘。
两种模式都写本地 JSON，不写飞书或下单。live 和 replay 的文件结构不同。
signals[].entry 是信号价。research/huimaqiang/huimaqiang_portfolio.py 另取下一分钟开盘价模拟成交。
"""

from __future__ import annotations

import argparse
from bisect import bisect_left
from datetime import datetime, timedelta
import json
import math
from pathlib import Path
import pickle
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from config import huimaqiang as H  # noqa: E402
from engine import v7_universe as universe  # noqa: E402
from engine.v7_execution import trade_price  # noqa: E402

MINUTE_DIR = ROOT / "data/minute/by_stock"


def positive(*values):
    return all(isinstance(x, (float, int)) and math.isfinite(x) and x > 0 for x in values)


def clean_name(name):
    name = str(name or "").strip().upper()
    return bool(name) and "ST" not in name and "退" not in name


class Data:
    """全程只读。分钟数据为原价，日线锚点和出场也必须使用原价。"""

    def __init__(self):
        def load(path):
            if not path.is_file():
                raise SystemExit(f"[hmq] 缺少缓存 {path}")
            with path.open("rb") as f:
                return pickle.load(f)

        self.master = load(universe.CACHE)
        self.ind = load(ROOT / "research/selection_lab/industry_map.pkl")
        self.lim = load(ROOT / "data/limit/limit_list.pkl")
        self.m = load(ROOT / "data/backtest/cache/marketx_live_raw.pkl")
        self.days = sorted(self.m)
        self.di = {d: i for i, d in enumerate(self.days)}
        self._sec_cnt = {}
        self._up = {}

    def freshness(self):
        return {
            "marketx_last": self.days[-1],
            "marketx_start": self.days[0],
            "limit_last": max(self.lim, default=""),
            "master_through": self.master["through"],
            "prices": "raw",
        }

    def bar(self, code, date):
        return (self.m.get(date) or {}).get(code) or {}

    def up_codes(self, date):
        if date not in self._up:
            self._up[date] = {
                x["ts_code"] for x in self.lim.get(date) or () if x.get("limit") == "U" and x.get("ts_code")
            }
        return self._up[date]

    def sector_count(self, date):
        """行业热度沿用全市场涨停家数，同一代码只计一次。"""
        if date not in self._sec_cnt:
            cnt = {}
            for c in self.up_codes(date):
                sector = self.ind.get(c)
                if sector:
                    cnt[sector] = cnt.get(sector, 0) + 1
            self._sec_cnt[date] = cnt
        return self._sec_cnt[date]


def first_board_ok(D: Data, code: str, date: str) -> tuple[bool, str, dict]:
    """用 D 日及此前五个完整交易日筛选首板。"""
    i = D.di.get(date)
    if i is None or i < 5 or any(D.lim.get(d) is None for d in D.days[i - 5 : i]):
        return False, "缺前5日涨停池", {}
    if date > D.master["through"] or not universe.eligible(D.master, code, date):
        return False, "无当日主板非ST资格", {}
    row = next((x for x in D.lim.get(date) or () if x.get("ts_code") == code and x.get("limit") == "U"), None)
    if not row or not clean_name(row.get("name")):
        return False, "非有效涨停", {}
    sector = D.ind.get(code)
    count = D.sector_count(date).get(sector, 0)
    if count < H.SECTOR_LIMIT_MIN:
        return False, "板块涨停数不足", {}
    try:
        turnover, opened = float(row["turnover_ratio"]), float(row["open_times"])
    except (KeyError, TypeError, ValueError):
        return False, "换手率或开板次数缺失", {}
    if not H.TURNOVER_MIN <= turnover <= H.TURNOVER_MAX:
        return False, "换手率不合格", {}
    if not (opened.is_integer() and 0 <= opened <= H.OPEN_TIMES_MAX):
        return False, "开板次数不合格", {}
    ft = str(row.get("first_time") or "").strip().zfill(6)
    if (
        not ft.isdigit()
        or len(ft) != 6
        or not "092500" <= ft <= H.FIRST_TIME_MAX
        or ft[2:4] >= "60"
        or ft[4:] >= "60"
    ):
        return False, "首封时间不合格", {}
    b = D.bar(code, date)
    o, c, h, low, amt = (b.get(key) for key in ("open", "close", "high", "low", "amount"))
    if not positive(o, c, h, low, amt) or not low <= o < c <= h:
        return False, "首板日量价无效或非阳线", {}
    if any(code in D.up_codes(d) for d in D.days[i - 5 : i]):
        return False, "前5日已涨停", {}
    return (
        True,
        "ok",
        {
            "code": code,
            "board_date": date,
            "lowD": low,
            "closeD": c,
            "openD": o,
            "amountD": amt,
            "upper": low + H.UPPER_HALF * (c - low),
            "sector": sector,
            "sector_up": count,
            "turnover": turnover,
            "first_time": ft,
        },
    )


def candidates(D: Data, date: str):
    """回放日或实时当天，统一从严格早于当天的日线取 D+2 至 D+5。"""
    i = bisect_left(D.days, date)
    for k in range(H.PULLBACK_MIN_DAYS, H.PULLBACK_MAX_DAYS + 1):
        if i < k:
            break
        board = D.days[i - k]
        for code in sorted(D.up_codes(board)):
            ok, _, base = first_board_ok(D, code, board)
            if ok:
                yield base, k


def read_minutes(code, dates):
    """按股票流式读取。仅将所需日期转换为 pandas，避免反复解析整只股票的五年分钟线。"""
    import pyarrow as pa
    import pyarrow.compute as pc
    import pyarrow.parquet as pq

    path = MINUTE_DIR / f"{code.replace('.', '_')}.parquet"
    if not path.is_file():
        return {}
    keys = [f"{d[:4]}-{d[4:6]}-{d[6:]}" for d in sorted(set(dates))]
    try:
        table = pq.read_table(path, columns=["trade_time", "open", "close", "low", "high", "amount"])
    except (OSError, pa.ArrowInvalid) as exc:
        print(f"[hmq] 分钟文件不可用 {code} {type(exc).__name__}", file=sys.stderr)
        return {}
    stamps = pc.cast(table["trade_time"], pa.string())
    mask = pc.is_in(pc.utf8_slice_codeunits(stamps, 0, 10), value_set=pa.array(keys))
    df = table.filter(mask).to_pandas()
    ts = df.trade_time.astype(str)
    df["hh"] = ts.str.slice(11, 16)
    return {
        day.replace("-", ""): g.sort_values("hh").set_index("hh")
        for day, g in df.groupby(ts.str.slice(0, 10))
    }


def clock_ticks(entry_time):
    """本地分时缓存 09:30 含集合竞价，午后从 13:01 起。"""
    return [
        f"{m // 60:02}:{m % 60:02}"
        for m in (*range(570, 691), *range(781, 901))
        if f"{m // 60:02}:{m % 60:02}" <= entry_time
    ]


TICKS = clock_ticks(H.ENTRY_TIME)


def snapshot(frame):
    """截断后检查分钟完整性。缺分、重复、NaN 均不能用缩小的累计额触发。"""
    if frame is None:
        return None
    sub = frame[frame.index <= H.ENTRY_TIME]
    if sub.index.tolist() != TICKS or sub[["low", "amount", "close"]].isna().any().any():
        return None
    amount = float(sub.amount.sum())
    if sub.amount.min() < 0 or not math.isfinite(amount):
        return None
    if not positive(float(sub.low.min()), float(sub.low.max()), float(sub.close.iloc[-1])):
        return None
    return {
        "price": round(float(sub.close.iloc[-1]), 3),
        "low": round(float(sub.low.min()), 3),
        "amount_k": amount / 1000,
        "n_bars": len(sub),
        "px_time": H.ENTRY_TIME,
    }


def judge(base, snap, k):
    if not H.PULLBACK_MIN_DAYS <= k <= H.PULLBACK_MAX_DAYS:
        return False, "超出回调窗口"
    if not snap:
        return False, "无有效快照"
    amt, low, px = (snap.get(key) for key in ("amount_k", "low", "price"))
    if not positive(amt, low, px) or low > px:
        return False, "快照量价异常"
    if amt > base["amountD"] * H.VOL_SHRINK_RATIO:
        return False, "累计成交额过高"
    if low < base["lowD"] * H.LOW_BREAK_TOL:
        return False, "跌破首板低点容忍线"
    if px < base["upper"] - 1e-8:
        return False, "未达首板低点至收盘价的中点"
    return True, "signal"


def adjusted_base(D, base, completed, pre_close=None):
    """以每日除权参考昨收折算首板价格。信号日只读取已知的昨收，不引用收盘。"""
    scale, last = 1.0, base["closeD"]
    for day in completed:
        b = D.bar(base["code"], day)
        if not positive(b.get("pre_close"), b.get("close")):
            return None
        scale *= b["pre_close"] / last
        last = b["close"]
    if pre_close is not None:
        scale *= pre_close / last
    return {**base, **{key: base[key] * scale for key in ("lowD", "closeD", "openD", "upper")}}


def precheck(D: Data, base, prev_date):
    """昨日破位只标注，不改变基准信号。交易日轴起点前上市的天数是下界。"""
    code = base["code"]
    y = D.bar(code, prev_date)
    start, end = D.di[base["board_date"]], D.di[prev_date]
    anchor = adjusted_base(D, base, D.days[start + 1 : end + 1])
    if not anchor or not positive(y.get("low"), y.get("close")):
        return {"known": False}
    floor, upper = anchor["lowD"] * H.LOW_BREAK_TOL, anchor["upper"]
    listed = D.master["stocks"][code][1]
    lower_bound = listed < D.days[0]
    age = end - bisect_left(D.days, listed) + 1
    return {
        "known": True,
        "prev_date": prev_date,
        "prev_close": y["close"],
        "prev_low": y["low"],
        "hard_floor": round(floor, 3),
        "need_price": round(upper, 3),
        "broke_floor": y["low"] < floor,
        "close_below_floor": y["close"] < floor,
        "need_gain_pct": round((upper / y["close"] - 1) * 100, 2),
        "likely_out": y["low"] < floor,
        "listed_days": age,
        "listed_days_lower_bound": lower_bound,
        "listed_ok": None if lower_bound and age < 60 else age >= 60,
    }


def signal(D, base, k, date, snap, *, live=False):
    """盘中和历史回放共享同一条信号路径。当天实时资格另查腾讯个股名称。"""
    if not snap:
        return None, "无有效快照"
    code = base["code"]
    if live:
        name, pre = snap["name"], snap["pre_close"]
        if not clean_name(name) or not universe.eligible(D.master, code, date, exclude_st=False):
            return None, "当日ST或退市"
    else:
        if date > D.master["through"] or not universe.eligible(D.master, code, date):
            return None, "当日无主板非ST资格"
        name = universe.stock_name(D.master, code, date)
        pre = D.bar(code, date).get("pre_close")
    if not positive(pre):
        return None, "缺当日参考昨收"
    start, end = D.di[base["board_date"]], bisect_left(D.days, date)
    anchor = adjusted_base(D, base, D.days[start + 1 : end], pre)
    if not anchor:
        return None, "区间日线不完整"
    ok, why = judge(anchor, snap, k)
    if not ok:
        return None, why
    px = snap["price"]
    if (
        trade_price(
            {"open": px, "pre_close": pre, "up_limit": snap.get("up_limit")},
            side="buy",
            code=code,
            date=date,
            name=name,
        )
        is None
    ):
        return None, "涨停不追"
    return {
        **anchor,
        "pre_close": pre,
        "k": k,
        "name": name,
        "entry_date": date,
        "entry": px,
        "snap_low": snap["low"],
        "snap_amount_k": snap["amount_k"],
        "px_time": snap["px_time"],
        "stop_px": round(px * (1 - H.STOP_PCT / 100), 3),
        "target_px": round(px * (1 + H.TARGET_PCT / 100), 3),
        "precheck": precheck(D, base, D.days[end - 1]),
        "exit_deadline_hint": f"最长计划持有 {H.MAX_HOLD_DAYS} 个交易日",
    }, why


def priority(h):
    return h["entry_date"], -h["sector_up"], abs(h["turnover"] - 10), h["code"]


def replay_range(D: Data, lo: str, hi: str):
    """按股票流式回放。此处只判信号，撮合由单仓模拟独立处理。"""
    days = [d for d in D.days if lo <= d <= hi]
    if not days or days[-1] > D.master["through"]:
        raise ValueError("回放无交易日或超出证券主表覆盖")
    if any(
        D.lim.get(d) is None for d in D.days[max(0, D.di[days[0]] - H.PULLBACK_MAX_DAYS - 5) : D.di[days[-1]]]
    ):
        raise ValueError("历史涨停池存在缺日")
    by_code, boards = {}, set()
    for date in days:
        for base, k in candidates(D, date):
            boards.add((base["code"], base["board_date"]))
            by_code.setdefault(base["code"], []).append((base, k, date))
    hits, missing, limit_up, no_amount = [], 0, 0, 0
    n_no_minute = 0
    for code, events in by_code.items():
        frames = read_minutes(code, [date for _, _, date in events])
        n_no_minute += int(not frames)
        for base, k, date in events:
            frame = frames.get(date)
            snap = snapshot(frame)
            missing += int(snap is None)
            if snap and snap["amount_k"] == 0:
                no_amount += 1
                continue
            hit, why = signal(D, base, k, date, snap)
            limit_up += int(why == "涨停不追")
            if hit:
                hits.append(hit)
    n_events = sum(map(len, by_code.values()))
    return sorted(hits, key=priority), {
        "n_board_ok": len(boards),
        "n_events": n_events,
        "n_codes": len(by_code),
        "n_no_minute": n_no_minute,
        "n_no_amount": no_amount,
        "n_limit_up": limit_up,
        "n_incomplete_snapshots": missing,
        "n_hits": len(hits),
        "n_drops": n_events - len(hits) - missing,
    }


def live_calendar(pro, today):
    """交易日历独立核对最近 10 个交易日，防止两个缓存一起过期却互相通过。"""
    start = (datetime.strptime(today, "%Y%m%d") - timedelta(days=40)).strftime("%Y%m%d")
    cal = pro.trade_cal(exchange="SSE", start_date=start, end_date=today)
    rows = {str(r.cal_date): int(r.is_open) for r in cal.itertuples()}
    if rows.get(today) == 0:
        return []
    if rows.get(today) != 1:
        raise ValueError("交易日历缺当日")
    days = sorted(d for d, is_open in rows.items() if d < today and is_open == 1)
    n = H.PULLBACK_MAX_DAYS + 5
    if len(days) < n:
        raise ValueError("交易日历覆盖不足")
    return days[-n:]


def stale_sources(D, dates):
    stale = []
    if [d for d in D.days if d <= dates[-1]][-len(dates) :] != dates or any(
        not D.m.get(day) for day in dates
    ):
        stale.append("marketx_live_raw")
    if any(day not in D.lim or D.lim[day] is None for day in dates):
        stale.append("limit_list")
    if D.master["through"] < dates[-1]:
        stale.append("v7_security_master")
    return stale


def parse_quote(quote, today):
    """按个股源时间取快照，避免用最新一只的时间掩盖其他过期报价。"""
    ts = str(quote.get("quote_ts") or "")
    if (
        len(ts) != 14
        or not ts.isdigit()
        or ts[:12] != today + H.ENTRY_TIME.replace(":", "")
        or ts[12:] >= "60"
    ):
        return None
    try:
        px, low, amt, pre = (float(quote[key]) for key in ("price", "low", "amount_wan", "pre_close"))
        up_limit = float(quote.get("limit_up_px") or 0)
    except (KeyError, ValueError, TypeError):
        return None
    name = str(quote.get("name") or "").strip()
    if not name or not positive(px, low, amt, pre) or low > px:
        return None
    return {
        "price": px,
        "low": low,
        "amount_k": amt * 10,
        "pre_close": pre,
        "px_time": ts,
        "name": name,
        "up_limit": up_limit if positive(up_limit) else None,
    }


def scan_live(D, today, now, fetch, sleep=time.sleep):
    """调度时刻与信号时刻分离。报价缺失、过期或不完整时拒绝发整池信号。"""
    pool = list(candidates(D, today))
    prev = D.days[bisect_left(D.days, today) - 1]
    candidates_out = [
        {"code": b["code"], "board_date": b["board_date"], "k": k, "precheck": precheck(D, b, prev)}
        for b, k in pool
    ]
    out_count = sum(bool(x["precheck"].get("likely_out")) for x in candidates_out)
    unknown = sum(not x["precheck"]["known"] for x in candidates_out)
    payload = {
        "signals": [],
        "candidate_pool": len(pool),
        "candidates": candidates_out,
        "precheck_summary": {
            "prev_date": prev,
            "likely_out": out_count,
            "unknown": unknown,
            "still_alive": len(pool) - out_count - unknown,
        },
        "params": {
            "stop_pct": H.STOP_PCT,
            "target_pct": H.TARGET_PCT,
            "max_hold_days": H.MAX_HOLD_DAYS,
            "entry_time": H.ENTRY_TIME,
        },
    }
    start = now()
    if start.strftime("%Y%m%d") != today or not H.START_TIME <= start.strftime("%H:%M") <= H.ENTRY_TIME:
        return dict(payload, skipped="outside_window", note="不在尾盘扫描窗口"), 0
    if not pool:
        return dict(payload, note="无合格首板候选"), 0
    hour, minute = map(int, H.ENTRY_TIME.split(":"))
    target = start.replace(hour=hour, minute=minute, second=5, microsecond=0)
    if start < target:
        print(f"[hmq] 候选 {len(pool)} 条，等候 {H.ENTRY_TIME} 行情", file=sys.stderr, flush=True)
        sleep((target - start).total_seconds())
    if now().strftime("%Y%m%d%H:%M") != today + H.ENTRY_TIME:
        return dict(payload, skipped="missed_window", note="错过快照窗口"), 1
    codes = sorted({b["code"] for b, _ in pool})
    try:
        quotes, _ = fetch(codes)
    except OSError as exc:
        return dict(payload, skipped="fetch_error", note=f"行情获取失败 {type(exc).__name__}"), 1
    snaps = {c: parse_quote(quotes.get(c) or {}, today) for c in codes}
    missing = [c for c, snap in snaps.items() if not snap]
    if missing:
        return dict(
            payload, skipped="invalid_quotes", missing=missing, note="个股报价缺失、过期或异常，未生成信号"
        ), 1
    hits, drops = [], []
    for (base, k), info in zip(pool, candidates_out):
        hit, why = signal(D, base, k, today, snaps[base["code"]], live=True)
        if hit:
            hits.append(hit)
        else:
            drops.append(dict(info, reason=why))
    payload.update(
        signals=sorted(hits, key=priority),
        rejected=drops,
        snapshot={
            "source": "tencent qt.gtimg.cn",
            "n_quotes": len(codes),
            "quote_ts": max(s["px_time"] for s in snaps.values()),
        },
    )
    return payload, 0


def run_live(D, today, realtime):
    try:
        dates = live_calendar(realtime._base_pro(), today)
    except Exception as exc:
        return {"skipped": "calendar_error", "note": f"交易日历不可用 {type(exc).__name__}"}, 1
    if not dates:
        return {"skipped": "non_trading", "note": "非交易日"}, 0
    stale = stale_sources(D, dates)
    if stale:
        return {"skipped": "stale_cache", "note": f"T-1={dates[-1]} 缓存缺日 {stale}"}, 8
    return scan_live(D, today, lambda: datetime.now(realtime.SHANGHAI), realtime.fetch_quotes)


def main() -> int:
    ap = argparse.ArgumentParser(description="H01 纸面信号，14:46 启动，14:50 快照")
    ap.add_argument("--mode", choices=("live", "replay"), default="live")
    ap.add_argument("--date", help="回放日 YYYYMMDD")
    ap.add_argument("--start", help="回放起 YYYYMMDD")
    ap.add_argument("--end", help="回放止 YYYYMMDD")
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()
    if (a.mode == "live" and (a.date or a.start or a.end)) or (a.date and (a.start or a.end)):
        ap.error("回放日期只用于 replay，单日和区间二选一")
    D = Data()
    if a.mode == "live":
        from datahub import realtime

        today = realtime.today_str()
        part, rc = run_live(D, today, realtime)
        out = a.out or ROOT / f"reports/hmq_live_{today}.json"
        payload = {"date": today, "signals": [], "exit_code": rc, **part}
    else:
        lo, hi = a.date or a.start or D.days[0], a.date or a.end or D.days[-1]
        signals, meta = replay_range(D, lo, hi)
        days = [d for d in D.days if lo <= d <= hi]
        payload = {"range": [days[0], days[-1]], "n_days": len(days), "meta": meta, "signals": signals}
        out = a.out or ROOT / "reports/hmq_replay.json"
        rc = 0
    payload.update(
        strategy=H.STRATEGY_ID, mode=a.mode, source=D.freshness(), disclaimer="纸面信号，不自动下单"
    )
    if a.mode == "live" and not a.out and payload.get("skipped") and out.is_file():
        # 窗口外手动检查不能覆盖当日已落盘的正式快照。
        existing = json.loads(out.read_text(encoding="utf-8"))
        if not existing.get("skipped") and existing.get("date") == today:
            out = ROOT / f"reports/hmq_skipped_{today}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=1, allow_nan=False), encoding="utf-8")
    print(
        f"[hmq] {payload.get('note', '')} 候选={payload.get('candidate_pool', payload.get('meta', {}).get('n_events'))}"
        f" 信号={len(payload['signals'])} {out}",
        file=sys.stderr,
    )
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
