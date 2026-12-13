"""盘中主题 V7 修正版。默认离线独立重建已确认核心池，显式 --supplement-from 会联网补行情。
分别统计已观测成分、价格相关性代理和静态回填。每组比较回踩与确认，跨组允许重叠。
信号后下一根连续分钟开盘入场，次日起尝试退出。收益按完成事件计，不代表单仓复利。
多角色版默认写入 research/theme_intraday/backtest_v7_multirole.json，可用 --out 另存。"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path
from statistics import fmean, median

import numpy as np

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from datahub.minute_io import load_bars
from datahub.pickle_io import write_pickle
from engine.v7_limits import halted_at
from engine.v7_universe import eligible
from research.concept_roles.intraday import HISTORY
from research.theme_intraday.role_rules import RULESET
from research.theme_intraday.scripts.build_core_history_full import DATA, THEMES, Market, indices, load

COST = 0.0037
MODES = ("observed", "correlation", "static")
ENTRY_MODES = ("touch", "confirm")


def snapshots():
    """同日采集时间不同，统一到下一交易日才允许使用。没有已知成员时不补静态名单。"""
    events = defaultdict(dict)
    for path in (DATA / "theme_map").glob("ths_members_????????.pkl"):
        day = path.stem[-8:]
        witness = path.with_name("market_theme_heat_" + day + ".json")
        if not witness.exists():
            continue
        meta = json.loads(witness.read_bytes())
        if meta.get("date") != day or meta.get("generated_at", "")[:10].replace("-", "") != day:
            continue
        for code, theme in load(path).items():
            if code in THEMES and theme.get("members"):
                events[code][day] = theme["members"]
    cache = DATA / "plugin/quantbox_ths_members_cache.json"
    if cache.exists():
        data = json.loads(cache.read_bytes())
        day = data["fetched_at"][:10].replace("-", "")
        for code, rows in data["boards"].items():
            if code in THEMES and rows:
                events[code][day] = [r["code"] for r in rows]
    return events


def correlated(market, prices, start):
    """用起点前 60 个交易日的收益率与已发布指数做相关性排序，取前 50 只作代理。"""
    i = market.index[start]
    if i < 61:
        return []
    dates = market.days[i - 61 : i]
    if any(d not in prices for d in dates):
        return []
    x = np.array([prices[d] for d in dates])
    x = x[1:] / x[:-1] - 1
    x -= x.mean()
    codes = sorted(c for c in market.raw[dates[-1]] if eligible(market.master, c, dates[-1]))
    if not codes or not np.linalg.norm(x):
        return []
    y = np.array(
        [[market.raw[d].get(c, {}).get("pct_chg", np.nan) for d in dates[1:]] for c in codes],
        dtype=float,
    )
    y -= y.mean(axis=1, keepdims=True)
    denominator = np.linalg.norm(y, axis=1) * np.linalg.norm(x)
    valid = np.isfinite(denominator) & (denominator > 0)
    corr = np.sum(y[valid] * x, axis=1) / denominator[valid]
    return np.array(codes)[valid][np.argsort(-corr, kind="stable")[:50]].tolist()


def calendar(days, histories):
    """histories 是按成员可见日期分组的历史。快照与回撤确认均需早于信号日。"""
    result = {}
    stamps = sorted(histories)
    for day in days:
        seen = [s for s in stamps if s < day]
        if not seen:
            continue
        latest = seen[-1]
        known = [e for e in histories[latest] if e["confirmed"] and e["confirmed"] < day]
        if known:
            result[day] = (latest, max(known, key=lambda e: e["confirmed"]))
    return result


EXTRA = DATA / "theme_intraday/limits"


def official_limits(pro, *, day=None, code=None, start=None, end=None):
    """按交易日取市场截面，或按代码取缺失的单股历史。"""
    spec = dict(trade_date=day) if day else dict(ts_code=code, start_date=start, end_date=end)
    frame = pro.stk_limit(**spec, fields="trade_date,ts_code,up_limit,down_limit", limit=6000)
    if (
        frame is None
        or frame.empty
        or len(frame) >= 6000
        or frame.duplicated(["trade_date", "ts_code"]).any()
    ):
        raise ValueError(f"官方边界缺失或达到分页上限 {spec}")
    quotes = {}
    for row in frame.itertuples():
        if (
            day
            and row.trade_date != day
            or code
            and (row.ts_code != code or not start <= row.trade_date <= end)
        ):
            raise ValueError(f"官方边界不匹配 {spec}")
        if (
            row.down_limit
            and row.up_limit
            and 0 < row.down_limit < row.up_limit
            and math.isfinite(row.up_limit)
        ):
            quotes[row.ts_code if day else row.trade_date] = (float(row.up_limit), float(row.down_limit))
    if len(quotes) < (1000 if day else 1):
        raise ValueError(f"官方边界覆盖不足 {spec}")
    return quotes


class Bounds:
    """默认离线。显式补数时只新增本方向的缺口缓存，保留共享数据原值。"""

    def __init__(self, days, supplement_from=None):
        self.files = defaultdict(list)
        self.stops = {}
        for path in (DATA / "limit/price_bounds").glob("*_????????_????????.pkl"):
            code, start, end = path.stem.split("_")
            if code == "suspensions":
                self.stops[start, end] = path
            else:
                self.files[code].append(path)
        if not self.stops:
            raise ValueError("缺少本地停牌区间")
        self.start, self.end = max(self.stops, key=lambda span: span[1])
        self.halts = load(self.stops[self.start, self.end])
        self.cache = {}
        self.daily = {}
        self.auxiliary = set()
        self.aux_checks = 0
        self.pro = None
        self.through = days[-1]
        self.supplement_from = supplement_from
        if supplement_from:
            from datahub.rate_limit import get_pro

            if supplement_from not in days:
                raise ValueError("补数起点需为行情缓存内交易日")
            EXTRA.mkdir(parents=True, exist_ok=True)
            self.pro = get_pro()
        for d in days:
            if d > self.end:
                path = EXTRA / f"stops_{d}.pkl"
                if not path.exists() and self.pro and d >= supplement_from:
                    frame = self.pro.suspend_d(
                        trade_date=d,
                        suspend_type="S",
                        limit=5000,
                        fields="ts_code,trade_date,suspend_timing,suspend_type",
                    )
                    if frame is None or len(frame) >= 5000:
                        raise ValueError(f"停牌数据未就绪 {d}")
                    pauses = {}
                    for rec in frame.fillna("").itertuples():
                        if rec.trade_date != d or rec.suspend_type != "S":
                            raise ValueError(f"停牌记录不匹配 {d}")
                        pauses.setdefault((d, rec.ts_code), []).append(rec.suspend_timing)
                    write_pickle(path, pauses)
                if not path.exists():
                    break
                self.halts.update(load(path))
                self.end = d
            path = EXTRA / f"limits_{d}.pkl"
            if not path.exists() and self.pro and d >= supplement_from:
                write_pickle(path, official_limits(self.pro, day=d))
            if path.exists():
                self.daily[d] = load(path)

    def get(self, code, day):
        if not self.start <= day <= self.end:
            return None
        if code not in self.cache:
            quotes = {}
            for path in sorted(EXTRA.glob(f"{code}_????????_????????.pkl")):
                quotes.update(load(path))
            # 主观研究另有按证券存放的官方 stk_limit 原价历史。先核对本地
            # 两个来源的重叠日期，只补缺日，不向生产目录写入或推测涨跌幅。
            aux = DATA / "subjective_inputs" / "limits" / f"{code}.json"
            if not quotes and not self.files[code] and self.pro and not aux.is_file():
                path = EXTRA / f"{code}_{self.start}_{self.through}.pkl"
                quotes = official_limits(self.pro, code=code, start=self.start, end=self.through)
                write_pickle(path, quotes)
            for path in sorted(self.files[code], key=lambda p: p.stem[-8:]):
                quotes.update(load(path))
            if aux.is_file():
                for d, pair in json.loads(aux.read_bytes()).items():
                    if not self.start <= d <= self.end:
                        continue
                    if len(pair) != 2 or not 0 < pair[1] < pair[0] or not math.isfinite(pair[0]):
                        raise ValueError(f"无效官方限价 {code} {d}")
                    prior = quotes.get(d) or self.daily.get(d, {}).get(code)
                    if prior is not None:
                        if tuple(prior) != tuple(pair):
                            raise ValueError(f"官方限价冲突 {code} {d}")
                        self.aux_checks += 1
                    else:
                        quotes[d] = tuple(pair)
                        self.auxiliary.add(code)
            self.cache[code] = quotes
        pair = self.cache[code].get(day) or self.daily.get(day, {}).get(code)
        if pair and pair[1] == 0.01 and pair[0] in (99999.999, 999999.999):
            return None
        return pair

    def missing_bars(self, code, day):
        """仅为完全缺失的股票日补一分钟数据，不修改共享 parquet。"""
        path = EXTRA / f"bars_{code}_{day}.pkl"
        if path.exists():
            return load(path)
        if self.pro is None or day < self.supplement_from:
            return None
        date = f"{day[:4]}-{day[4:6]}-{day[6:]}"
        frame = self.pro.stk_mins(
            ts_code=code, freq="1min", start_date=f"{date} 09:30:00", end_date=f"{date} 15:00:00"
        )
        if frame is None or frame.empty:
            return None
        import pandas as pd

        frame = frame.copy()
        frame["trade_time"] = pd.to_datetime(frame["trade_time"])
        if set(frame["ts_code"]) != {code} or set(frame["trade_time"].dt.strftime("%Y%m%d")) != {day}:
            raise ValueError(f"分钟数据日期或证券不符 {code} {day}")
        frame = frame.drop_duplicates("trade_time", keep="last").sort_values("trade_time")
        bars = morning_bars(frame, {day}).get(day)
        if bars is None or not np.array_equal(bars[:, 0], np.arange(570, 691)):
            raise ValueError(f"上午分钟不全 {code} {day}")
        write_pickle(path, bars)
        return bars


def minute_days(code, days):
    frame = load_bars(code, min(days), max(days))
    if frame is None or frame.empty:
        return {}
    return morning_bars(frame, days)


def morning_bars(frame, days):
    t = frame["trade_time"].dt
    frame["day"] = t.year * 10000 + t.month * 100 + t.day
    frame["minute"] = t.hour * 60 + t.minute
    morning = frame.loc[frame.day.isin({int(d) for d in days}) & frame.minute.between(570, 690)]
    return {
        str(d): g[["minute", "open", "close", "vol", "amount"]].to_numpy(dtype=float)
        for d, g in morning.groupby("day")
    }


def hm(t):
    return f"{int(t) // 60:02d}:{int(t) % 60:02d}"


def first_limit(bars, up):
    """09:30 至 10:30 首次有成交且分钟收盘到达官方涨停价。"""
    for t, _, close, vol, amount in bars:
        if t > 630:
            break
        if vol > 0 and amount > 0 and abs(close - up) < 0.005:
            return t
    return None


def entry(bars, front_time, bounds, mode):
    """从开盘累计 VWAP；只买下一根连续分钟的开盘，不按信号价回填。"""
    up, down = bounds
    volume = amount = 0
    touch = None
    for i, (t, _, close, vol, value) in enumerate(bars):
        if t != 570 + i or t >= 690 or not np.isfinite([vol, value]).all() or min(vol, value) < 0:
            break
        if vol <= 0 or value <= 0:
            continue
        volume += vol
        amount += value
        if t < max(600, front_time) or not down - 0.005 <= close <= up + 0.005:
            continue
        vwap = amount / volume
        if touch is None:
            if close > vwap * 1.005:
                continue
            touch = (t, close)
            if mode == "confirm":
                continue
        elif t > touch[0] + 3:
            break
        elif close < vwap * 1.005 or close <= touch[1]:
            continue
        if i + 1 >= len(bars):
            return None
        next_t, price, _, next_vol, next_amount = bars[i + 1]
        if (
            next_t != t + 1
            or next_t > 690
            or not next_vol > 0
            or not next_amount > 0
            or not down + 0.005 < price < up - 0.005
        ):
            return None
        return {"signal_time": hm(t), "entry_time": hm(next_t), "entry": round(float(price), 2)}
    return None


def settle(market, bounds, code, day, price):
    """次日开盘开始尝试卖出，停牌或开盘跌停递延。无法核实的持仓单独报告。"""
    initial = market.factors.get(day, {}).get(code)
    if not initial or not initial > 0:
        return {"unresolved": "entry_factor"}
    start = market.index[day] + 1
    for i in range(start, len(market.days)):
        d = market.days[i]
        if d > bounds.end:
            break
        if halted_at(bounds.halts.get((d, code), ()), "09:30"):
            continue
        quote = market.raw[d].get(code)
        limits = bounds.get(code, d)
        factor = market.factors.get(d, {}).get(code)
        if not quote or not limits or not factor or not factor > 0:
            return {"unresolved": "exit_data"}
        p = quote.get("open")
        if not p or not 0 < p <= limits[0] + 0.005:
            return {"unresolved": "exit_price"}
        if p <= limits[1] + 0.005:
            continue
        return dict(
            exit_date=d,
            exit_price=p,
            delayed_days=i - start,
            ret=p * factor / (price * initial) - 1 - COST,
        )
    return {"unresolved": "end_of_sample"}


def simulate(market, bounds, theme, schedules, diagnostics):
    required = defaultdict(set)
    for schedule in schedules.values():
        for d, (_, ep) in schedule.items():
            for core in ep["cores"]:
                required[core["code"]].add(d)
    bars = {c: minute_days(c, days) for c, days in required.items()}
    for mode, schedule in schedules.items():
        last = -5
        counts = diagnostics[mode]
        for d, (observed, ep) in schedule.items():
            i = market.index[d]
            if i - last < 5:
                continue
            pool = {}
            fronts = []
            identities = defaultdict(set)
            for core in ep["cores"]:
                identities[core["code"]].add(core["role"])
            for code, roles in identities.items():
                if not eligible(market.master, code, d):
                    counts["ineligible"] += 1
                    continue
                halts = bounds.halts.get((d, code), ())
                if "" in halts:
                    counts["suspended"] += 1
                    continue
                b = bars[code].get(d)
                limits = bounds.get(code, d)
                if b is None and limits:
                    b = bounds.missing_bars(code, d)
                if b is None or not limits:
                    counts["missing_bars" if b is None else "missing_bounds"] += 1
                    continue
                ft = first_limit(b, limits[0])
                if ft is not None and not halted_at(halts, hm(ft)):
                    fronts.append((ft, code))
                pool[code] = (roles, b, limits, halts)
            if not fronts:
                continue
            ft, front = min(fronts)
            last = i
            counts["events"] += 1
            for code, (roles, b, limits, halts) in pool.items():
                if not (roles & {"中军", "弹性"}) or code == front:
                    continue
                for strategy in ENTRY_MODES:
                    signal = entry(b, ft, limits, strategy)
                    if not signal or halted_at(halts, signal["entry_time"]):
                        continue
                    result = settle(market, bounds, code, d, signal["entry"])
                    yield dict(
                        theme=theme,
                        membership=mode,
                        observed=observed or None,
                        confirmed=ep["confirmed"],
                        date=d,
                        role="、".join(sorted(roles)),
                        front=front,
                        front_time=hm(ft),
                        code=code,
                        strategy=strategy,
                        **signal,
                        **result,
                    )


def unique_orders(details):
    """同一策略同日同股只采用最早的信号。同分钟并发按主题名确定归属。"""
    seen = set()
    for row in sorted(details, key=lambda r: (r["date"], r["entry_time"], r["theme"])):
        key = (row["membership"], row["strategy"], row["date"], row["code"])
        if key not in seen:
            seen.add(key)
            yield row


def stats(rows):
    rr = [x["ret"] for x in rows if "ret" in x and math.isfinite(x["ret"])]
    return {
        "n": len(rr),
        "unresolved": len(rows) - len(rr),
        "win": round(sum(r > 0 for r in rr) / len(rr) * 100, 2) if rr else None,
        "mean": round(fmean(rr) * 100, 3) if rr else None,
        "median": round(median(rr) * 100, 3) if rr else None,
        "without_best3": round(fmean(sorted(rr)[:-3]) * 100, 3) if len(rr) > 3 else None,
    }


def run(supplement_from=None):
    market = Market()
    bounds = Bounds(market.days, supplement_from)
    days = [d for d in market.days if bounds.start <= d <= bounds.end]
    observed, members = snapshots(), load("ths/ths_member.pkl")
    details, diagnostics, coverage = [], {m: Counter() for m in MODES}, {}
    for code, name, prices, waves in indices():
        if code not in THEMES:
            continue

        def history(pool):
            return list(market.history(code, name, waves, pool))

        histories = {
            "observed": {day: history(lambda _, m=m: m) for day, m in observed[code].items()},
            "static": {"": history(lambda _: members[code])},
            "correlation": {"": history(lambda start: correlated(market, prices, start))},
        }
        schedules = {k: calendar(days[:-1], v) for k, v in histories.items()}
        coverage[name] = {
            "code": code,
            "through": max(prices),
            "observations": sorted(observed[code]),
            "active_days": {k: len(v) for k, v in schedules.items()},
        }
        details.extend(simulate(market, bounds, name, schedules, diagnostics))
    if set(coverage) != set(THEMES.values()):
        raise ValueError(f"主题指数不完整，缺少 {set(THEMES.values()) - set(coverage)}")
    details = list(unique_orders(details))
    variants = {}
    for mode in MODES:
        for strategy in ENTRY_MODES:
            selected = [r for r in details if r["membership"] == mode and r["strategy"] == strategy]
            variants[f"{mode}|{strategy}"] = {
                **stats(selected),
                "to_2024": stats([r for r in selected if r["date"] < "20250101"]),
                "from_2025": stats([r for r in selected if r["date"] >= "20250101"]),
                "by_theme": {n: stats([r for r in selected if r["theme"] == n]) for n in coverage},
            }
    return {
        "from": days[0],
        "role_rules": RULESET,
        "through": days[-1],
        "cost": COST,
        "auxiliary_bounds": {"symbols": len(bounds.auxiliary), "matched_days": bounds.aux_checks},
        "supplement_days": sorted(bounds.daily),
        "coverage": coverage,
        "diagnostics": diagnostics,
        "variants": variants,
        "details": details,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--supplement-from",
        metavar="YYYYMMDD",
        help="从指定交易日补齐官方截面、停牌区间，并补无缓存的核心股历史。默认离线。",
    )
    parser.add_argument(
        "--out", type=Path, default=HISTORY / "backtest_v7_multirole.json"
    )
    args = parser.parse_args()
    report = run(args.supplement_from)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    # 明细一笔一行，便于逐笔对账和比较多次运行的差异。
    details = report.pop("details")
    head = json.dumps(report, ensure_ascii=False, indent=1, allow_nan=False)[:-2]
    body = ",\n".join(json.dumps(row, ensure_ascii=False, allow_nan=False) for row in details)
    args.out.write_text(head + ',\n "details": [\n' + body + "\n ]\n}\n", encoding="utf-8")
    for label, result in report["variants"].items():
        print(label, {k: v for k, v in result.items() if k != "by_theme"})


if __name__ == "__main__":
    main()
