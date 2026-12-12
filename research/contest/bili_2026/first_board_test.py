"""UP B 教学规则的日线近似，从 2026-10-01 起取涨停表连板数为 1 的股票。
次日开盘观察，再下一日开盘退出，扣每只股票十万元名义金额的估算往返费。
仅打印统计。trades 为股票事件数，win 和 mean 均按实际入场日的等权收益计算。"""

from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from config.fees import round_trip_pct
from engine.v7_universe import eligible
from scripts.blogger_common import full_code, load_pickle, valid_price


def daily_returns(market, limits, master):
    days = sorted(market)
    if days[-1] > master["through"]:
        raise ValueError("证券主表未覆盖行情末日")
    by_day = {}
    for i in range(1, len(days) - 1):
        signal, entry, end = days[i - 1 : i + 2]
        if signal < "20261001":
            continue
        rows = {}
        for item in limits[signal]:
            code = full_code(item["ts_code"])
            if item.get("limit") != "U" or item.get("limit_times") != 1:
                continue
            if not code or not eligible(master, code, signal) or not eligible(master, code, entry):
                continue
            last = market[signal].get(code, {}).get("close")
            buy = market[entry].get(code, {}).get("open")
            sell = market[end].get(code, {}).get("open")
            if not all(valid_price(px) for px in (last, buy, sell)) or buy / last >= 1.095:
                continue
            rows[code] = (item, (sell / buy - 1) * 100 - round_trip_pct(100_000, code))
        if rows:
            by_day[entry] = list(rows.values())
    return by_day


def run(by_day, predicate, label):
    daily = []
    n = 0
    for day in sorted(by_day):
        values = [net for item, net in by_day[day] if predicate(item)]
        if values:
            daily.append(np.mean(values))
            n += len(values)
    if not daily:
        print(label, "no trades")
        return
    daily = np.array(daily)
    equity = np.cumprod(np.r_[1, 1 + daily / 100])
    dd = equity / np.maximum.accumulate(equity) - 1
    print(
        f"{label} days={len(daily)} trades={n} win={(daily > 0).mean():.1%} mean={daily.mean():+.2f}% "
        f"cum={equity[-1] - 1:+.2%} mdd={dd.min():.2%}"
    )


if __name__ == "__main__":
    by_day = daily_returns(
        load_pickle("data/backtest/cache/marketx_live.pkl"),
        load_pickle("data/limit/limit_list.pkl"),
        load_pickle("data/alt/v7_security_master.pkl"),
    )
    run(by_day, lambda r: True, "first_board_all")
    run(by_day, lambda r: r.get("open_times") is not None and r["open_times"] <= 2, "first_board_open<=2")
    run(by_day, lambda r: r.get("open_times") == 0, "first_board_open0")
    run(by_day, lambda r: float(r.get("amount") or 0) >= 5e8, "first_board_amt>=5e8")
