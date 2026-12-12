"""仅离线评估旧版个人博主文本样本。比较下一开盘全选与前一收盘站上 MA20。

与当前 OCR + LLM 分钟台账分开。实验日历和拆分固定，不读取旧收益或博主排名。
"""

from bisect import bisect_right
from collections import Counter
import json
from pathlib import Path
from statistics import mean
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from config.fees import round_trip_pct
from engine.v7_universe import eligible
from scripts.blogger_common import KOL, full_code, load_pickle, valid_price

START, SPLIT, END = "20220104", "20261001", "20261211"


def above_ma20(market, factors, code, days, i):
    # i 是预定买入日，只读截至上一交易日收盘已知的行情和因子。
    if i < 20:
        return False
    prices = []
    for day in days[i - 20 : i]:
        close = market[day].get(code, {}).get("close")
        factor = factors.get(day, {}).get(code)
        if not valid_price(close) or not valid_price(factor):
            return False
        prices.append(close * factor)
    return prices[-1] > mean(prices)


def open_price(quote, *, buy):
    """用主板 10% 估计涨跌停，按分四舍五入。特殊无涨跌幅限制日也保守处理。"""
    price, last = quote.get("open"), quote.get("pre_close")
    if not valid_price(price) or not valid_price(last):
        return None
    cents, prev = round(price * 100), round(last * 100)
    if buy and cents >= (prev * 11 + 5) // 10:
        return None
    if not buy and cents <= (prev * 9 + 5) // 10:
        return None
    return price


def replay(posts, market, factors, master):
    days = sorted(d for d in market if START <= d <= END)
    if not days or days[-1] > master["through"]:
        raise ValueError("缺少行情或证券主表覆盖不完整")
    counts = Counter()
    signals = set()
    for post in posts:
        date, code = post["date"], full_code(post["full"])
        if not (post["personal"] and START <= date < END and code and eligible(master, code, date)):
            continue
        i = bisect_right(days, date)
        if i < len(days) and eligible(master, code, days[i]):
            signals.add((i, code))

    counts["signals"] = len(signals)
    trades = []
    for i, code in sorted(signals):
        entry_day = days[i]
        trend = above_ma20(market, factors, code, days, i)
        entry = open_price(market[entry_day].get(code, {}), buy=True)
        if not entry:
            counts["skipped_entry"] += 1
            continue
        # 次日开盘不能卖出则顺延，不剔除这类持仓来美化收益。
        for j in range(i + 1, len(days)):
            exit_day = days[j]
            exit_price = open_price(market[exit_day].get(code, {}), buy=False)
            if not exit_price:
                continue
            f0, f1 = factors[entry_day].get(code), factors[exit_day].get(code)
            if not valid_price(f0) or not valid_price(f1):
                raise ValueError(f"{code} {entry_day} 或 {exit_day} 复权因子缺失")
            gross = (exit_price * f1 / (entry * f0) - 1) * 100
            net = gross - round_trip_pct(100_000, code)
            if j > i + 1:
                counts["deferred"] += 1
            if entry_day < SPLIT <= exit_day:
                counts["purged"] += 1
            else:
                trades.append(
                    {"entry": entry_day, "exit": exit_day, "code": code, "trend": trend, "net": net}
                )
            break
        else:
            counts["unresolved"] += 1
    return counts, trades


def stats(trades):
    if not trades:
        return {"n": 0}
    returns = [t["net"] for t in trades]
    return {
        "n": len(returns),
        "entry_days": len({t["entry"] for t in trades}),
        "net_win_pct": round(mean(v > 0 for v in returns) * 100, 2),
        "mean_net_pct": round(mean(returns), 3),
    }


def main():
    posts = json.loads((KOL / "analysis2.json").read_text(encoding="utf-8"))["rows"]
    counts, trades = replay(
        posts,
        load_pickle("data/backtest/cache/marketx_live_raw.pkl"),
        load_pickle("data/adj/adj_factor.pkl"),
        load_pickle("data/alt/v7_security_master.pkl"),
    )
    print(json.dumps(counts))
    for label, period in (
        ("early", [t for t in trades if t["entry"] < SPLIT]),
        ("late", [t for t in trades if t["entry"] >= SPLIT]),
    ):
        print(label, "all", stats(period), "above_ma20", stats([t for t in period if t["trend"]]))


if __name__ == "__main__":
    main()
