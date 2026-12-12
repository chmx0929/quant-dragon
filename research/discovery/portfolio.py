"""自主研究独立的开盘撮合和单仓资金账，不与实盘共享状态。"""
from collections import Counter
from decimal import Decimal, ROUND_DOWN
import json
import math

from config import fees
from engine.v7_execution import trade_price
from engine.v7_limits import CACHE, halted_at
from research.discovery.dataset import DATA, OUT, START, END, check_period, read, save


INITIAL = 40_000.0
LOCAL_LIMITS = OUT / "price_limits"
DAILY_LIMITS = DATA / "theme_intraday/limits"


class Limits:
    """共享只读的官方行情缓存。缺失的证券日仅写入本方向的本机目录。"""

    def __init__(self, days, fetch=False):
        self.fetch = fetch
        self.by_code = {}
        self.daily = {}
        self.stops = {}
        self.loaded = set()
        paths = sorted(CACHE.glob(f"suspensions_{START}_????????.pkl"))
        if not paths:
            raise FileNotFoundError("缺少停牌缓存")
        latest = paths[-1]
        self.stops = read(latest)
        for day in days:
            if day > latest.stem[-8:]:
                self.stops.update(read(DAILY_LIMITS / f"stops_{day}.pkl"))
            path = DAILY_LIMITS / f"limits_{day}.pkl"
            if path.is_file():
                self.daily[day] = read(path)

    def get(self, code, day):
        if code not in self.by_code:
            prices = {}
            local = LOCAL_LIMITS / f"{code}.json"
            if local.exists():
                prices.update(json.loads(local.read_text(encoding="utf8")))
            for folder in (DAILY_LIMITS, CACHE):
                for path in sorted(folder.glob(f"{code}_????????_????????.pkl")):
                    prices.update(read(path))
            self.by_code[code] = prices
        prices = self.by_code[code]
        bounds = prices.get(day) or self.daily.get(day, {}).get(code)
        if not bounds and self.fetch and code not in self.loaded:
            from datahub.rate_limit import get_pro
            check_period(day)
            frame = get_pro().stk_limit(ts_code=code, start_date=START, end_date=END,
                                        fields="trade_date,ts_code,up_limit,down_limit")
            rows = {}
            if frame is None:
                raise RuntimeError(f"价格边界请求失败 {code}")
            for b in frame.itertuples():
                if b.ts_code != code or not START <= b.trade_date <= END:
                    raise ValueError("返回了计划外证券或日期")
                if 0 < b.down_limit < b.up_limit and math.isfinite(b.up_limit):
                    rows[b.trade_date] = [float(b.up_limit), float(b.down_limit)]
            save(LOCAL_LIMITS / f"{code}.json", rows)
            self.loaded.add(code)
            self.by_code[code] = rows | prices
            bounds = rows.get(day)
        if not bounds or not 0 < bounds[1] < bounds[0] or not math.isfinite(bounds[0]):
            raise ValueError(f"{day} {code} 缺官方边界，检查缓存或显式加 --fetch-limits")
        return bounds


def opening(p, limits, i, j, side):
    """只允许当时有报价、未停牌且不受方向边界阻挡的开盘价。"""
    code, day = p.codes[j], p.days[i]
    price = float(p.open[i, j])
    if not math.isfinite(price) or price <= 0:
        return None, "no_open"
    if halted_at(limits.stops.get((day, code), ()), "09:30"):
        return None, "halt"
    up, down = limits.get(code, day)
    if not down - 1e-7 <= price <= up + 1e-7:
        raise ValueError(f"{code} {day} 开盘价与官方边界冲突")
    price = trade_price(dict(open=price, up_limit=up, down_limit=down), side=side, code=code, date=day)
    return (price, "filled") if price else (None, "limit")


def limit_price(reference):
    return float((Decimal(str(reference)) * Decimal("1.03")).quantize(Decimal(".01"), rounding=ROUND_DOWN))


def buy_cost(value, code, slip_mult):
    return fees.buy_cash(value, code) + value * fees.SLIPPAGE * (slip_mult - 1)


def sell_value(value, code, slip_mult):
    return fees.sell_cash(value, code) - value * fees.SLIPPAGE * (slip_mult - 1)


def size_at_cap(cash, cap, code, slip_mult):
    """报单手数只看开盘前的可用现金和委托限价。"""
    shares = int(cash / (cap * 100)) * 100
    while shares and buy_cost(shares * cap, code, slip_mult) > cash:
        shares -= 100
    return shares


def replay(p, signal, limits, horizon, *, slip_mult=1, initial=INITIAL):
    """收盘生成信号，下一交易日开盘撮合。卖出日可在收盘重新发出买入信号。"""
    if horizon not in (1, 4, 10):
        raise ValueError("持有规则只支持 1、4、10")
    take = .05 if horizon == 10 else .03
    check_period(p.days[-1])
    cash, position, pending = initial, None, None
    trades, equity, skips = [], [], Counter()
    for i, day in enumerate(p.days):
        # 若开盘已有持仓，只尝试处理卖单。当日卖出的资金不能用于同一开盘。
        if position:
            j = position["column"]
            if position.get("exit_signal"):
                price, reason = opening(p, limits, i, j, "sell")
                if price is None:
                    skips["sell_" + reason] += 1
                    position["deferred"] += 1
                else:
                    factor = p.factor[i, j]
                    if not math.isfinite(factor) or factor <= 0:
                        raise ValueError("缺卖出日复权因子")
                    value = position["shares"] * (price * float(factor) / position["factor"])
                    proceeds = sell_value(value, position["code"], slip_mult)
                    cash += proceeds
                    trades.append({**position, "exit": day, "exit_px": price, "proceeds": proceeds,
                                   "net_pct": (proceeds / position["cost"] - 1) * 100,
                                   "account_pct": (cash / position["initial_cash"] - 1) * 100,
                                   "cash_after": cash})
                    position = None
        elif pending is not None:
            j = int(pending)
            code, reference = p.codes[j], p.pre_close[i, j]
            if not p.valid[i, j]:
                skips["entry_ineligible"] += 1
            elif not math.isfinite(reference) or reference <= 0:
                skips["no_reference"] += 1
            else:
                cap = limit_price(reference)
                shares = size_at_cap(cash, cap, code, slip_mult)
                price, reason = opening(p, limits, i, j, "buy")
                if price is None:
                    skips["buy_" + reason] += 1
                elif price >= cap:
                    skips["buy_cap"] += 1
                elif not shares:
                    skips["no_cash"] += 1
                else:
                    factor = float(p.factor[i, j])
                    if not math.isfinite(factor) or factor <= 0:
                        raise ValueError("缺买入日复权因子")
                    cost = buy_cost(shares * price, code, slip_mult)
                    position = dict(code=code, column=j, signal=p.days[i-1], entry=day,
                                    entry_index=i, cap=cap, entry_px=price, shares=shares,
                                    initial_cash=cash, cost=cost, factor=factor, deferred=0, mark=shares * price)
                    cash -= cost
        pending = None
        if position:
            j = position["column"]
            close, factor = p.close[i, j], p.factor[i, j]
            if math.isfinite(close) and close > 0:
                if not math.isfinite(factor) or factor <= 0:
                    raise ValueError("缺收盘复权因子")
                position["mark"] = float(close * factor / position["factor"]) * position["shares"]
            else:
                skips["last_mark_used"] += 1
            if not position.get("exit_signal"):
                pnl = position["mark"] / (position["entry_px"] * position["shares"]) - 1
                age = i - position["entry_index"] + 1
                trigger = ("time" if age >= horizon else "gain" if pnl >= take - 1e-12
                           else "loss" if pnl <= -.05 + 1e-12 else None)
                if trigger:
                    position.update(exit_signal=day, trigger=trigger)
        elif signal[i] >= 0:
            pending = signal[i]
        equity.append(cash + (position["mark"] if position else 0))
    return dict(trades=trades, days=p.days, equity=equity, initial=initial, position=position,
                pending=p.codes[int(pending)] if pending is not None else None, skips=dict(skips))
