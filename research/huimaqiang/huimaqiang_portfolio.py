#!/usr/bin/env python3
"""H01 单仓纸面回测。信号来自统一回放，不读取旧版按收盘预筛的事件文件。
14:50 信号在下一根分钟开盘尝试买入。第一个可卖日是买入次日。
净收益使用按名义金额估算的往返费率，回撤仅反映平仓序列，未平仓仍占用资金。
默认写 reports/hmq_execution.json，不同步飞书。"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import sys
from collections import Counter

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from config import fees, huimaqiang as H  # noqa: E402
from engine.v7_execution import trade_price  # noqa: E402
from engine.v7_universe import stock_name  # noqa: E402
from research.huimaqiang.huimaqiang_scan import (  # noqa: E402
    Data,
    clock_ticks,
    positive,
    priority,
    read_minutes,
    replay_range,
)

TICKS = clock_ticks("15:00")
FILL_TIME = TICKS[TICKS.index(H.ENTRY_TIME) + 1]


def entry_fill(hit, frame):
    """在信号后第一分钟模拟限价买入，不允许在见到信号的同一根 K 线成交。"""
    if frame is None or (frame.index == FILL_TIME).sum() != 1:
        return None
    bar = frame.loc[FILL_TIME]
    px = round(float(bar.open), 3)
    if not positive(px, float(bar.amount)) or px > hit["entry"] * (1 + H.MAX_ENTRY_PREMIUM):
        return None
    return trade_price(
        {"open": px, "pre_close": hit["pre_close"]}, side="buy", code=hit["code"], date=hit["entry_date"]
    )


def exit_day(frame, *, day, code, name, pre, basis, deadline, pending):
    """触发止盈/止损后，按下一根可卖分钟开盘价模拟。停牌或跌停顺延。"""
    stop, target = basis * (1 - H.STOP_PCT / 100), basis * (1 + H.TARGET_PCT / 100)
    for row in frame.itertuples():
        tick = row.Index
        if deadline and tick >= FILL_TIME and not pending:
            pending = "time"
        amount = float(row.amount)
        if not math.isfinite(amount) or amount < 0:
            raise ValueError(f"{code} {day} {tick} 分钟成交额异常")
        if not amount:
            continue
        if not positive(float(row.open), float(row.high), float(row.low)):
            raise ValueError(f"{code} {day} {tick} 分钟价格异常")
        if pending:
            px = trade_price(
                {"open": round(float(row.open), 3), "pre_close": pre},
                side="sell",
                code=code,
                date=day,
                name=name,
            )
            if px is not None:
                return px, tick, pending
        elif round(float(row.low), 3) <= stop:
            pending = "stop"
        elif round(float(row.high), 3) >= target:
            pending = "target"
    return None, None, pending


def simulate(D, hit, end):
    code, date = hit["code"], hit["entry_date"]
    start, last = D.di[date], D.di[end]
    frame = read_minutes(code, [date]).get(date)
    entry = entry_fill(hit, frame)
    if entry is None:
        return None
    result = {
        "code": code,
        "board_date": hit["board_date"],
        "entry_date": date,
        "entry": entry,
        "signal_price": hit["entry"],
        "k": hit["k"],
        "exit_date": None,
    }
    basis = entry
    close = D.bar(code, date)["close"]
    pending = None
    # 按批读取：若到期不能成交，继续尝试至样本结束。未平仓占用仓位。
    for i in range(start + 1, last + 1, H.MAX_HOLD_DAYS):
        days = D.days[i : min(last + 1, i + H.MAX_HOLD_DAYS)]
        frames = read_minutes(code, days)
        for day in days:
            deadline = D.di[day] - start >= H.MAX_HOLD_DAYS
            bar = D.bar(code, day)
            if not bar:
                if deadline and not pending:
                    pending = "time"
                continue
            if not positive(bar.get("close"), bar.get("pre_close"), close):
                raise ValueError(f"{code} {day} 日线异常")
            basis *= bar["pre_close"] / close
            close = bar["close"]
            frame = frames.get(day)
            if frame is None or frame.index.tolist() != TICKS:
                raise ValueError(f"{code} {day} 持仓分钟不完整，无法估算出场")
            px, tick, pending = exit_day(
                frame,
                day=day,
                code=code,
                name=stock_name(D.master, code, day),
                pre=bar["pre_close"],
                basis=basis,
                deadline=deadline,
                pending=pending,
            )
            if px is not None:
                cost = fees.round_trip_pct(H.INITIAL_CAPITAL, code) / 100
                return dict(
                    result,
                    exit_date=day,
                    exit_time=tick,
                    exit_px=px,
                    reason=pending,
                    basis=basis,
                    ret=(px / basis * (1 - cost) - 1) * 100,
                )
    return dict(result, reason=pending or "open")


def portfolio(hits, execute, accept):
    """同日只尝试首选，卖出当日不重入；同一首板只成交一次。"""
    if H.MAX_POSITIONS != 1:
        raise ValueError("H01 组合模型只支持单仓")
    trades, counts, used = [], Counter(), set()
    busy_until = ""
    attempted = ""
    for hit in sorted(hits, key=priority):
        date = hit["entry_date"]
        key = hit["code"], hit["board_date"]
        if not accept(hit):
            counts["filtered"] += 1
        elif date <= busy_until or key in used:
            counts["occupied_or_used"] += 1
        elif date == attempted:
            counts["lower_rank"] += 1
        else:
            attempted = date
            row = execute(hit)
            if row is None:
                counts["unfilled"] += 1
                continue
            trades.append(row)
            used.add(key)
            busy_until = row["exit_date"] or "99999999"
    return trades, dict(counts)


def summarize(rows):
    returns = [r["ret"] for r in rows if r["exit_date"]]
    equity = peak = 1.0
    drawdown = 0
    for ret in returns:
        equity *= 1 + ret / 100
        peak = max(equity, peak)
        drawdown = min(drawdown, (equity / peak - 1) * 100)
    n = len(returns)
    return {
        "closed": n,
        "open": len(rows) - n,
        "win_pct": 100 * sum(x > 0 for x in returns) / n if n else None,
        "mean_pct": sum(returns) / n if n else None,
        "net_pct": 100 * (equity - 1),
        "realized_mdd_pct": drawdown,
    }


def above_limit_down(h):
    """研究对照：不接 14:50 仍处于跌停价的信号。"""
    return (
        trade_price(
            {"open": h["entry"], "pre_close": h["pre_close"]},
            side="sell",
            code=h["code"],
            date=h["entry_date"],
        )
        is not None
    )


def compare(D, hits, end, split):
    memo, variants = {}, {}

    def execute(hit):
        key = hit["entry_date"], hit["board_date"], hit["code"]
        if key not in memo:
            memo[key] = simulate(D, hit, end)
        return memo[key]

    for name, accept in (
        ("baseline", lambda h: True),
        ("avoid_limit_down", above_limit_down),
        ("early_pullback", lambda h: h["k"] < H.PULLBACK_MAX_DAYS),
    ):
        trades, counts = portfolio(hits, execute, accept)
        # 前段仅计切分日前已平仓交易，后段按开仓日分组，组合状态跨期继承。
        variants[name] = {
            "counts": counts,
            "full": summarize(trades),
            "before": summarize([t for t in trades if (t["exit_date"] or end) < split]),
            "after": summarize([t for t in trades if t["entry_date"] >= split]),
            "trades": trades,
        }
    return variants


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--start", default="20220104")
    ap.add_argument("--end")
    ap.add_argument("--split", default="20250101")
    ap.add_argument("--out", type=Path, default=ROOT / "reports/hmq_execution.json")
    args = ap.parse_args()
    D = Data()
    days = [d for d in D.days if args.start <= d <= (args.end or D.days[-1])]
    if not days:
        ap.error("无交易日")
    hits, meta = replay_range(D, days[0], days[-1])
    variants = compare(D, hits, days[-1], args.split)
    result = {
        "strategy": H.STRATEGY_ID,
        "range": [days[0], days[-1]],
        "split": args.split,
        "meta": meta,
        "source": D.freshness(),
        "variants": variants,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf8")
    print(meta)
    for name, v in variants.items():
        print(name, v["full"], v["after"])
    print(args.out)


if __name__ == "__main__":
    main()
