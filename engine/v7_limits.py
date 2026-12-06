"""按证券缓存交易所每日价格边界，只在实际撮合时取成交日一行（原始价）。"""
from pathlib import Path
import pickle

from datahub.pickle_io import write_pickle

CACHE = Path(__file__).resolve().parents[1] / "data/limit/price_bounds"


def halted_at(timings, time):
    """S 为停牌，空区间为全天。带秒的区间按所给时刻比对。"""
    now = (time + ":00")[:8]
    for timing in timings:
        if not timing:
            return True
        for interval in timing.split(","):
            start, end = interval.split("-")
            if (start + ":00")[:8] <= now < (end + ":00")[:8]:
                return True
    return False


class DailyPriceBounds:
    def __init__(self, start, end):
        self.start, self.end = start, end
        self.by_code = {}
        self.official = 0
        self.missing = set()
        self.halted = set()
        self.suspensions = None

    def _suspensions(self):
        path = CACHE / f"suspensions_{self.start}_{self.end}.pkl"
        if path.is_file():
            with path.open("rb") as fh:
                return pickle.load(fh)
        from datahub.rate_limit import get_pro
        pro = get_pro()
        stops = {}
        offset = 0
        while True:
            frame = pro.suspend_d(start_date=self.start, end_date=self.end, suspend_type="S",
                                  limit=5000, offset=offset,
                                  fields="ts_code,trade_date,suspend_timing,suspend_type")
            if frame is None:
                raise ValueError("交易日停牌数据未就绪")
            for row in frame.fillna("").itertuples():
                if row.suspend_type == "S":
                    stops.setdefault((row.trade_date, row.ts_code), []).append(row.suspend_timing)
            offset += len(frame)
            if len(frame) < 5000:
                break
        path.parent.mkdir(parents=True, exist_ok=True)
        write_pickle(path, stops)
        return stops

    def _load(self, code):
        path = CACHE / f"{code}_{self.start}_{self.end}.pkl"
        for cached in sorted(CACHE.glob(f"{code}_*.pkl")):
            _, start, end = cached.stem.rsplit("_", 2)
            if start > self.start or end < self.end:
                continue
            with cached.open("rb") as fh:
                return pickle.load(fh)
        from datahub.rate_limit import get_pro
        pro = get_pro()
        rows = {}
        offset = 0
        while True:
            frame = pro.stk_limit(ts_code=code, start_date=self.start, end_date=self.end,
                                  offset=offset, limit=5000, fields="trade_date,ts_code,up_limit,down_limit")
            if frame is None or (not len(frame) and not rows):
                raise ValueError(f"{code} 官方每日价格边界尚未就绪")
            for row in frame.itertuples():
                if row.ts_code != code or not (0 < row.down_limit < row.up_limit):
                    raise ValueError(f"{code} {row.trade_date} 官方每日价格边界无效")
                rows[str(row.trade_date)] = (float(row.up_limit), float(row.down_limit))
            offset += len(frame)
            if len(frame) < 5000:
                break
        path.parent.mkdir(parents=True, exist_ok=True)
        write_pickle(path, rows)
        return rows

    def quote(self, code, day, quote, time="09:30"):
        if self.suspensions is None:
            self.suspensions = self._suspensions()
        timings = self.suspensions.get((day, code), ())
        if time and halted_at(timings, time):
            self.halted.add((day, code))
            return None
        if not quote:
            return quote
        if timings:
            quote = dict(quote, suspend_intervals=timings)
        if quote.get("no_price_limit") or (quote.get("up_limit") and quote.get("down_limit")):
            self.official += 1
            return quote
        if code not in self.by_code:
            self.by_code[code] = self._load(code)
        limits = self.by_code[code].get(day)
        if limits is None:
            self.missing.add((day, code))
            return None  # 有行情、无当日上下限时保留未成交状态
        self.official += 1
        return dict(quote, up_limit=limits[0], down_limit=limits[1])
