"""用 UP 95391373 教学视频提炼的规则对本地日线做事件初筛，不解析标题荐股。
按入场后第 3、5、10 个交易日开盘价及十万元名义成本算各组笔均净收益和净胜率。
按事件统计，允许重叠，不处理跌停排队。与 B 站标题观察池、微博方向台账分别统计。"""

from collections import defaultdict
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from config.fees import round_trip_pct
from engine.v7_universe import eligible
from scripts.blogger_common import full_code, load_pickle, valid_price


def screen(market, limits, master):
    days = sorted(market)
    if days[-1] > master["through"]:
        raise ValueError("证券主表未覆盖研究结束日")
    # 明确区分缺失的涨停表与空涨停表。
    # 早期日线没有成交量 vol 字段，全窗口统一使用成交额 amount 代理量能。
    boards = [{x["ts_code"] for x in limits[day] if x.get("limit") == "U"} for day in days]
    results = defaultdict(lambda: {3: [], 5: [], 10: []})

    def quote(code, i, key):
        return market[days[i]].get(code, {}).get(key)

    def add(label, code, i):
        # 所有分组含基线共用交易日主板、上市满 60 个交易日、非 ST 和跳空限制。
        entry = quote(code, i, "open")
        last = quote(code, i - 1, "close")
        if not valid_price(entry) or not valid_price(last) or entry / last >= 1.095:
            return
        if not eligible(master, code, days[i]) or master["stocks"][code][1] > days[i - 60]:
            return
        cost = round_trip_pct(100_000, code)
        for hold, values in results[label].items():
            if i + hold >= len(days):
                continue
            out = quote(code, i + hold, "open")
            if valid_price(out):
                values.append((out / entry - 1) * 100 - cost)

    for i in range(60, len(days) - 4):
        day = days[i]
        prior = set().union(*boards[i - 5 : i])
        for code in boards[i] - prior:
            if not full_code(code) or not eligible(master, code, day):
                continue
            add("首板一进二", code, i + 1)
            if code in boards[i + 1] or not eligible(master, code, days[i + 1]):
                continue
            amounts = [quote(code, k, "amount") for k in range(i - 5, i + 2)]
            pct = quote(code, i + 1, "pct_chg")
            if not all(valid_price(v) for v in amounts) or pct is None or not -5 <= pct <= 5:
                continue
            if amounts[5] < 1.5 * sum(amounts[:5]) / 5:
                continue
            if amounts[6] <= 2 / 3 * amounts[5]:
                add("首板缩量次日", code, i + 2)
            elif amounts[6] > amounts[5]:
                add("首板放量对照", code, i + 2)

        for code, bar in market[day].items():
            if not code.startswith(("00", "60")):
                continue
            if i % 20 == 0 and full_code(code) and eligible(master, code, day):
                add("基线", code, i + 1)
            if (bar.get("pct_chg") or 0) < 5 or not full_code(code) or not eligible(master, code, day):
                continue
            prev_amount, amount = quote(code, i - 1, "amount"), bar.get("amount")
            if not valid_price(prev_amount) or not valid_price(amount) or amount < 2 * prev_amount:
                continue
            if (
                not valid_price(bar.get("close"))
                or not valid_price(bar.get("open"))
                or bar["close"] <= bar["open"]
            ):
                continue
            add("倍量阳", code, i + 1)
            low = bar.get("low")
            lows = [quote(code, k, "low") for k in range(i + 1, i + 4)]
            if valid_price(low) and all(valid_price(v) and v >= low for v in lows):
                add("倍量不穿", code, i + 4)
    return results


def main():
    results = screen(
        load_pickle("data/backtest/cache/marketx_live.pkl"),
        load_pickle("data/limit/limit_list.pkl"),
        load_pickle("data/alt/v7_security_master.pkl"),
    )
    for label, groups in results.items():
        print(label)
        for hold, returns in groups.items():
            v = np.array(returns)
            if len(v):
                print(f"  {hold}日 n={len(v)} 均值={v.mean():+.3f}% 胜率={(v > 0).mean():.1%}")


if __name__ == "__main__":
    main()
