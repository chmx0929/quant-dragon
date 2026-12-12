"""V7 开盘成交约束。持仓按实际卖出释放，未成交卖单跨交易日保留。"""
from decimal import Decimal, ROUND_CEILING, ROUND_HALF_UP
from math import isfinite
import pickle
from pathlib import Path


def high_open_cutoff(reference_price, gap_pct):
    """主板实际报价（元）的首个放弃价。复权价格须先换回原价。"""
    reference = Decimal(str(reference_price))
    multiplier = Decimal(1) + Decimal(str(gap_pct)) / 100
    return (reference * multiplier).quantize(Decimal("0.01"), rounding=ROUND_CEILING)


def high_open_blocked(price, reference, gap_pct, scale=1.0):
    """同一前复权基准的开盘价和除权参考价，先还原到分再判定。缺报价不买。"""
    if any(v is None or not isfinite(v) or v <= 0 for v in (price, reference, scale)):
        return True
    raw = Decimal(str(price / scale)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    ref = Decimal(str(reference / scale)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return raw >= high_open_cutoff(ref, gap_pct)


class PriceScale:
    """行情缓存的价格/未复权价。按缓存生成时的末次复权因子换算。"""

    def __init__(self, cache_path, factor_path):
        self.factor_path = Path(factor_path)
        self.raw = "raw" in Path(cache_path).stem
        self.factors = None
        self.dates = []
        self.last = {}

    def __call__(self, code, date):
        if self.factors is None:
            self.factors = {}
            if self.factor_path.exists() and not self.raw:
                with self.factor_path.open("rb") as f:
                    self.factors = pickle.load(f)
            self.dates = sorted(self.factors, reverse=True)
        if code not in self.last:
            self.last[code] = next((self.factors[d][code] for d in self.dates if code in self.factors[d]), None)
        if not self.last[code]:
            return 1.0
        factor = (self.factors.get(date) or {}).get(code)
        if factor is None:
            factor = next((self.factors[d][code] for d in self.dates
                           if d <= date and code in self.factors[d]), None)
        return float(factor) / float(self.last[code]) if factor else 1.0

    def raw_close(self, code, day, close, cache_end):
        """以这份前复权缓存的末日为锚，还原信号日收盘实际报价。"""
        if day != cache_end and not self.raw:
            close = close * self(code, cache_end) / self(code, day)
        return float(Decimal(str(close)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def trade_price(quote, *, side, code, date, name="", scale=1.0, field="open"):
    """返回匹配报价原单位的模拟成交价或 None。原价用 scale=1，复权行情按 scale 换算边界。"""
    if side not in ("buy", "sell"):
        raise ValueError("side 须为 buy 或 sell")
    if not quote or quote.get("is_suspended") or quote.get("trade_status") in ("停牌", "暂停交易"):
        return None
    px = quote.get(field)
    if not px or not isfinite(px) or px <= 0:
        return None
    if quote.get("no_price_limit") is True:
        return float(px)
    # 官方涨跌停价为未复权价（缓存构建仅缩放 OHLC、pre_close）。
    buy = side == "buy"
    limit = quote.get("up_limit" if buy else "down_limit")
    if limit is not None:
        limit = float(limit) * scale
    else:
        ref = quote.get("pre_close")
        if not ref or not isfinite(ref) or ref <= 0:
            return None
        if code[:3] in ("300", "301", "688", "689"):
            rate = 20
        elif code.endswith(".BJ"):
            rate = 30
        elif "ST" in name.upper() and date < "20260706":
            rate = 5
        else:
            rate = 10
        cents = int(round(ref / scale * 100))
        factor = 100 + rate if buy else 100 - rate
        bound = int((Decimal(cents) * factor / 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        bound = max(cents + 1, bound) if buy else max(1, min(cents - 1, bound))
        limit = bound * scale / 100
    if not isfinite(limit) or limit <= 0:
        return None
    if (buy and px >= limit - 1e-8) or (not buy and px <= limit + 1e-8):
        return None
    return float(px)


def sell_price(quote, **terms):
    return trade_price(quote, side="sell", **terms)


def match_exit_orders(positions, day, price_for, *, at_close=False):
    """开盘只能执行前一交易日及更早的卖单。收盘对照允许同日触发，始终遵守 T+1。"""
    remaining, fills = [], []
    for position in positions:
        signal = position.get("exit_signal_date")
        if not signal or day <= position["date"] or day < signal or (day == signal and not at_close):
            remaining.append(position)
            continue
        px = price_for(position)
        if px is None:
            remaining.append(position)
        else:
            fills.append((position, px))
    return remaining, fills


def has_entry_capacity(positions, sector, max_positions, max_per_sector):
    return (len(positions) < max_positions
            and sum(p["sector"] == sector for p in positions) < max_per_sector)
