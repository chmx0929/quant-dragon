"""成交台账的统一回放。逐次成交估费，每次完整建仓到清仓只计一笔收益。"""

from collections import defaultdict
from datetime import datetime, timedelta, timezone

from config.fees import buy_cash, sell_cash


def _execution_order(row):
    """交易日内优先按券商实际成交时刻，同一时刻或无回报时用登记时间。"""
    if not isinstance(row, dict):
        return "", "", ""
    day, recorded = str(row.get("date") or ""), str(row.get("ts") or "")
    local = timezone(timedelta(hours=8))
    for stamp in (row.get("filled_at"), recorded):
        if not stamp:
            continue
        try:
            dt = datetime.fromisoformat(str(stamp))
        except ValueError:
            continue
        if dt.tzinfo is not None:
            dt = dt.astimezone(local).replace(tzinfo=None)
        return day, dt.isoformat(timespec="microseconds"), recorded
    return day, recorded, recorded


def replay_fills(
    rows: list[dict], *, include_cycle_cash: bool = False
) -> tuple[list[dict], list[dict], list[dict]]:
    """按成交日期和流水顺序回放。卖出仅消耗上一交易日及更早的 FIFO 批次。

    仅在盯市时额外返回本轮累计买入成本和已卖净回款。持仓成本仍为余股 FIFO 均价。
    """
    lots = defaultdict(list)
    cycles, closed, errors = {}, [], []
    ordered = sorted(rows, key=_execution_order)
    for r in ordered:
        try:
            code, date = str(r["code"]), str(r["date"])
            qty, price = int(r["shares"]), float(r["price"])
            if not code or not r.get("side") or float(r["shares"]) != qty:
                raise ValueError
            if datetime.strptime(date, "%Y%m%d").strftime("%Y%m%d") != date:
                raise ValueError
        except (KeyError, TypeError, ValueError, OverflowError):
            errors.append(
                {
                    "kind": "invalid_fill",
                    "detail": "成交记录的证券、日期、方向、股数或价格无效",
                }
            )
            continue
        if qty <= 0 or not (0 < price < float("inf")):
            errors.append(
                {
                    "kind": "invalid_fill",
                    "code": code,
                    "detail": f"{date} 成交数量或价格无效",
                }
            )
            continue
        if r["side"] == "buy":
            lots[code].append({"entry_date": date, "entry": price, "shares": qty})
            cycle = cycles.setdefault(
                code,
                {
                    "code": code,
                    "name": r.get("name") or "",
                    "entry_date": date,
                    "shares": 0,
                    "cost": 0.0,
                    "proceeds": 0.0,
                },
            )
            cycle["shares"] += qty
            cycle["cost"] += qty * price
            cycle["cash_in"] = cycle.get("cash_in", 0.0) + buy_cash(qty * price, code)
            continue
        available = sum(lot["shares"] for lot in lots[code] if lot["entry_date"] < date)
        if r["side"] != "sell" or qty > available:
            errors.append(
                {
                    "kind": "invalid_fill",
                    "code": code,
                    "detail": f"{date} 申报卖出 {qty} 股，流水中 T+1 可卖 {available} 股",
                }
            )
            continue
        remain = qty
        while remain:
            lot = lots[code][0]
            take = min(remain, lot["shares"])
            lot["shares"] -= take
            remain -= take
            if not lot["shares"]:
                lots[code].pop(0)
        cycle = cycles[code]
        cycle["proceeds"] += qty * price
        cycle["cash_out"] = cycle.get("cash_out", 0.0) + sell_cash(qty * price, code)
        if not lots[code]:
            avg_in = cycle["cost"] / cycle["shares"]
            avg_out = cycle["proceeds"] / cycle["shares"]
            closed.append(
                {
                    **cycle,
                    "exit_date": date,
                    "entry": avg_in,
                    "exit": avg_out,
                    "reason": r.get("reason"),
                    "note": r.get("note") or "",
                    "ret_pct": (avg_out / avg_in - 1) * 100,
                }
            )
            del cycles[code]
    positions = []
    for code in sorted(cycles):
        remaining = lots[code]
        qty = sum(lot["shares"] for lot in remaining)
        positions.append(
            {
                "code": code,
                "name": cycles[code]["name"],
                "entry_date": remaining[0]["entry_date"],
                "shares": qty,
                "entry": sum(lot["shares"] * lot["entry"] for lot in remaining) / qty,
            }
        )
        if include_cycle_cash:
            positions[-1].update(
                cash_in=cycles[code]["cash_in"],
                cash_out=cycles[code].get("cash_out", 0.0),
            )
    return positions, closed, errors
