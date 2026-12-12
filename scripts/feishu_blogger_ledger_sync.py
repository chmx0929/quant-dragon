"""默认刷新博主项目的推荐台账及博主胜率页。--dry-run 只读本地数据，不访问飞书。
参考价取满足发布时间与分类完成约束的当日有效分钟。按 3 日标的毛涨跌判方向，
未满期或缺价不进命中率统计。此处不模拟交易、资金占用和费用。"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from datahub.minute_io import load_bars
from engine.v7_universe import stock_name
from scripts.blogger_common import (
    LEDGER,
    eligible_name,
    full_code,
    load_pickle,
    read_events,
    sync_table,
    valid_price,
)

HEADER = [
    "日期",
    "时间",
    "博主",
    "方向",
    "股票",
    "代码",
    "参考价",
    "价格来源",
    "1日%",
    "3日%",
    "5日%",
    "10日%",
    "状态",
    "原帖URL",
    "理由",
]
SCORE_HEADER = ["博主", "买入样本", "买入胜率%", "买入3日均值%", "卖出样本", "卖出正确率%", "卖出3日均值%"]


@lru_cache(maxsize=128)
def day_bars(code, day):
    return load_bars(code, day, day, adjust=False)


def minute_price(event, code):
    """同日首个有成交的分钟收盘。新记录不得早于分类完成或发帖满 10 分钟。"""
    day = event["date"]
    try:
        posted = datetime.fromisoformat(event.get("posted_at") or day + "T" + event["time"])
        available = datetime.fromisoformat(event["available_at"]) if event.get("available_at") else posted
    except (KeyError, TypeError, ValueError):
        return None, "时间缺失"
    target = max(posted + timedelta(minutes=10), available)
    close = datetime.strptime(day, "%Y%m%d").replace(hour=15)
    if target > close or posted.date() != close.date():
        return None, "当日已收盘"
    bars = day_bars(code, day)
    if bars is not None:
        valid = bars.loc[
            bars.trade_time.between(target, close) & (bars.close > 0) & (bars.vol > 0)
        ].sort_values("trade_time")
        for bar in valid.itertuples():
            if valid_price(bar.close):
                return float(bar.close), f"分钟 {bar.trade_time:%H:%M}"
    return None, "缺有效分钟"


def build_tables(events, market, factors, master):
    """原始分钟价与日收盘各乘当日复权因子。涨跌为标的毛涨跌，卖出看跌为正确。"""
    days = sorted(market)
    index = {day: i for i, day in enumerate(days)}
    rows = []
    scores = defaultdict(lambda: {"买入": [], "卖出": []})
    for event in events:
        day, direction, blogger = event["date"], event["direction"], event["blogger"]
        code = full_code(event["code"])
        name = stock_name(master, code, day) if day <= master["through"] else event.get("name")
        if not code or not eligible_name(name) or direction not in ("买入", "卖出"):
            continue
        price, src = minute_price(event, code)
        i = index.get(day)
        factor = factors.get(day, {}).get(code)
        results = []
        for n in (1, 3, 5, 10):
            value = None
            if price and valid_price(factor) and i is not None and i + n < len(days):
                end = days[i + n]
                close = market[end].get(code, {}).get("close")
                adj = factors.get(end, {}).get(code)
                if valid_price(close) and valid_price(adj):
                    value = round((close * adj / (price * factor) - 1) * 100, 2)
            results.append(value)

        r3 = results[1]
        status = "待回测"
        if r3 is not None:
            correct = r3 > 0 if direction == "买入" else r3 < 0
            status = "方向正确" if correct else "未命中"
            scores[blogger][direction].append(r3)
        rows.append(
            [
                day,
                event.get("time", ""),
                blogger,
                direction,
                name,
                code,
                price,
                src,
                *results,
                status,
                event.get("url", ""),
                (event.get("quote") or "")[:120],
            ]
        )

    score_rows = []
    for blogger, groups in scores.items():
        row = [blogger]
        for direction, sign in (("买入", 1), ("卖出", -1)):
            returns = groups[direction]
            n = len(returns)
            hits = sum(sign * value > 0 for value in returns)
            row.extend([n, round(hits / n * 100, 1) if n else "", round(sum(returns) / n, 2) if n else ""])
        score_rows.append(row)
    score_rows.sort(key=lambda row: row[2] if row[2] != "" else -1, reverse=True)
    return rows, score_rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    events = list(read_events(LEDGER))
    rows, score_rows = build_tables(
        events,
        load_pickle("data/backtest/cache/marketx_live_raw.pkl"),
        load_pickle("data/adj/adj_factor.pkl"),
        load_pickle("data/alt/v7_security_master.pkl"),
    )
    if not args.dry_run:
        sync_table("博主推荐台账", HEADER, rows, 300)
        sync_table("博主胜率", SCORE_HEADER, score_rows, 300)
    print(
        json.dumps(
            {
                "ledger": len(rows),
                "excluded": len(events) - len(rows),
                "priced": sum(r[6] is not None for r in rows),
                "bloggers": len(score_rows),
                "evaluated": sum(r[9] is not None for r in rows),
                "dry_run": args.dry_run,
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
