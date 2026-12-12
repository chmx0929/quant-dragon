"""只读日线缓存，不调用自动下载接口。"""
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
import pickle
from typing import Callable

from engine import v7_limits, v7_universe
from engine.v7_execution import trade_price

from .rules import price, validate

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
SUPPLEMENT = DATA / "theme_intraday/limits"


@dataclass
class Market:
    days: list
    raw: dict
    factors: dict
    master: dict
    stops: dict
    bounds: Callable
    sources: dict = field(default_factory=dict)

    def adjusted(self, d, c, px):
        factor = self.factors.get(d, {}).get(c)
        return px * factor if price(px) and price(factor) else None

    def price_limits(self, d, c):
        """取当日盘前公布的价格边界。无有效边界时不推算。"""
        if self.raw[d].get(c, {}).get("no_price_limit"):
            return None
        limits = self.bounds(c, d)
        if not limits or len(limits) != 2 or not all(map(price, limits)) or limits[1] >= limits[0]:
            return None
        if any(abs(x * 100 - round(x * 100)) > 1e-7 for x in limits):
            return None
        return limits

    def suspended(self, d, c):
        return v7_limits.halted_at(self.stops.get((d, c), ()), "09:30")

    def fill(self, d, c, side):
        """只读开盘时可知的原价、价格边界与停牌状态，不根据当日收盘或全天量决定成交。"""
        if self.suspended(d, c):
            return None, "suspended"
        quote = self.raw[d].get(c, {})
        px = quote.get("open")
        if not price(px):
            return None, "no_open"
        if not self.adjusted(d, c, px):
            return None, "no_factor"
        limits = self.price_limits(d, c)
        if limits is None:
            return None, "no_limits"
        up, down = limits
        if not down <= px <= up:
            return None, "outside_limits"
        fill = trade_price(dict(quote, up_limit=up, down_limit=down, no_price_limit=False),
                           side=side, code=c, date=d)
        return (fill, "filled") if fill else (None, "blocked")


def load_market(spec):
    lookback = validate(spec)
    sources = {}

    def read(path):
        info = path.stat()
        sources[path.relative_to(ROOT).as_posix()] = {"bytes": info.st_size, "mtime_ns": info.st_mtime_ns}
        with path.open("rb") as stream:
            return pickle.load(stream)

    start, end = spec["start"], spec["end"]
    master = read(v7_universe.CACHE)
    if master["through"] < end:
        raise ValueError("证券主表未覆盖结束日")
    idx = read(DATA / "index/sse_daily.pkl")
    days = sorted(d for d in idx if d <= end)
    selected = [d for d in days if d >= start]
    if not selected or max(idx) < end or min(idx) > start:
        raise ValueError("上证交易日缓存未覆盖区间或区间内没有交易日")
    days = days[max(0, len(days)-len(selected)-lookback):]
    # 在满足覆盖时优先选择最早的日期快照，避免依赖运行当天的最新快照。
    candidates = sorted(p for p in (DATA / "backtest/cache").glob("marketx_raw_????????_????????.pkl")
                        if p.stem[-8:] >= selected[-1] and p.stem.split("_")[2] <= selected[0])
    if not candidates:
        raise ValueError("没有覆盖所选区间的原价日线快照")
    raw = read(candidates[0])
    if not raw or min(raw) > selected[0]:
        raise ValueError("原价日线缺少回测起始交易日")
    first = min(raw)
    days = [d for d in days if d >= first]
    if any(not raw.get(d) for d in days) or any(selected[0] <= d <= end and d not in idx for d in raw):
        raise ValueError("原价日线与交易日日历不一致")
    codes = spec.get("codes", [s["code"] for s in spec.get("signals", [])])
    chosen = None if codes == "all" else set(codes)
    if chosen is not None and chosen - master["stocks"].keys():
        raise ValueError(f"主表未收录 {sorted(chosen - master['stocks'].keys())}")
    selected_days = set(days)
    for d in list(raw):
        if d not in selected_days:
            del raw[d]
        elif chosen is not None:
            raw[d] = {c: raw[d][c] for c in chosen if c in raw[d]}
    factors = read(DATA / "adj/adj_factor.pkl")
    if any(not factors.get(d) for d in days):
        raise ValueError("缺少交易日复权因子")
    needed = [p for p in sorted(v7_limits.CACHE.glob("suspensions_????????_????????.pkl"))
              if p.stem.split("_")[1] <= selected[0]]
    if not needed:
        raise ValueError("缺少停牌缓存")
    stop_file = max(needed, key=lambda p: p.stem[-8:])
    stops = read(stop_file)
    for d in selected:
        if d > stop_file.stem[-8:]:
            stops.update(read(SUPPLEMENT / f"stops_{d}.pkl"))

    @lru_cache(maxsize=32)
    def by_code(c):
        prices = {}
        for folder in (SUPPLEMENT, v7_limits.CACHE):
            for path in sorted(folder.glob(f"{c}_????????_????????.pkl")):
                prices.update(read(path))
        return prices

    @lru_cache(maxsize=8)
    def by_day(d):
        path = SUPPLEMENT / f"limits_{d}.pkl"
        return read(path) if path.is_file() else {}

    def bounds(c, d):
        return by_code(c).get(d) or by_day(d).get(c)

    return Market(days, raw, factors, master, stops, bounds, sources)
