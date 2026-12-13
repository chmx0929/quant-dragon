"""离线比较旧微博文字样本的两种入场假设，仅写专属探索目录。"""

from __future__ import annotations

from bisect import bisect_right
from collections import Counter, defaultdict
import hashlib
import json
from math import isfinite
import re
from statistics import fmean

from config.fees import round_trip_pct
from config.v7 import research_allowed
from engine.v7_execution import trade_price
from engine.v7_limits import CACHE, halted_at
from engine.v7_universe import eligible, stock_name
from research.cross_platform.weibo_kol_portfolio import replay as old_replay, stats as old_stats
from research.blogger.blogger_common import ROOT, KOL, full_code, load_pickle, valid_price

START, SPLIT, END = "20220104", "20261001", "20261211"
OUT = ROOT / "artifacts/optimization_20261212/blogger"
SUPPLEMENT = ROOT / "data/theme_intraday/limits"
LABELS = {"open": "开盘", "low": "H1 低开", "wait": "延时", "confirm": "H2 确认"}
PERIODS = {"early": "早段", "late": "后段", "all": "合计"}


def signal_keys(posts, days, master):
    """按入场日、交易所全码聚合。只保留历史简称或独立代码可核对的提及。"""
    keys = Counter()
    counts = Counter()
    for row in posts:
        code, day = full_code(row["full"]), row["date"]
        if not (row["personal"] and code and START <= day < END and eligible(master, code, day)):
            continue
        i = bisect_right(days, day)
        if i == len(days) or not eligible(master, code, days[i]):
            continue
        counts["eligible_mentions"] += 1
        text = row.get("text") or ""
        if stock_name(master, code, day) not in text and not re.search(
            rf"(?<!\d){code[:6]}(?!\d)", text
        ):
            counts["unverified"] += 1
            continue
        keys[days[i], code] += 1
    counts.update(signals=len(keys), duplicates=sum(keys.values()) - len(keys))
    return keys, counts


class OfflineLimits:
    """只读共享行情和已落盘的官方补充数据，不回退到联网下载。"""

    def __init__(self, days):
        stop_files = sorted(CACHE.glob(f"suspensions_{START}_????????.pkl"))
        if not stop_files:
            raise ValueError("缺少停牌缓存")
        latest = stop_files[-1]
        self.stops = load_pickle(latest)
        self.supplement = {}
        for day in days:
            if day > latest.stem[-8:]:
                self.stops.update(load_pickle(SUPPLEMENT / f"stops_{day}.pkl"))
            path = SUPPLEMENT / f"limits_{day}.pkl"
            if path.is_file():
                self.supplement[day] = load_pickle(path)
        self.by_code = {}
        self.extra = {}

    def get(self, day, code):
        if code not in self.by_code:
            # 只为本次探索补齐的官方数据优先级最低，不覆盖原有历史缓存。
            extra = OUT / "limits" / f"{code}.json"
            self.extra[code] = json.loads(extra.read_text(encoding="utf8")) if extra.exists() else {}
            prices = {}
            for directory in (SUPPLEMENT, CACHE):
                for path in sorted(directory.glob(f"{code}_????????_????????.pkl")):
                    prices.update(load_pickle(path))
            self.by_code[code] = prices
        return (self.by_code[code].get(day) or self.supplement.get(day, {}).get(code)
                or self.extra[code].get(day))


class LegacyLimits:
    """旧实验的全样本敏感性对照。统一用参考价 ±10%，不借用部分股票的官方数据。"""

    def __init__(self, raw):
        self.stops = {}
        self.raw = raw

    def get(self, day, code):
        ref = self.raw[day].get(code, {}).get("pre_close")
        if not valid_price(ref):
            return None
        cents = round(ref * 100)
        return tuple(((cents * rate + 5) // 10) / 100 for rate in (11, 9))


def match(day, code, price, side, limits, time="09:30"):
    if not valid_price(price):
        return None, "no_price"
    if halted_at(limits.stops.get((day, code), ()), time):
        return None, "halt"
    bounds = limits.get(day, code)
    if not bounds or not 0 < bounds[1] < bounds[0]:
        return None, "no_bounds"
    quote = {"open": price, "up_limit": bounds[0], "down_limit": bounds[1]}
    fill = trade_price(quote, side=side, code=code, date=day)
    return fill, "filled" if fill else "limit"


def observe(bars, opening):
    """bars 键为分钟结束时刻。信号只用 09:30–09:45，09:47 只取模拟成交价和有无成交。"""
    if not valid_price(opening):
        return None
    volume = amount = 0.0
    for minute in range(30, 46):
        bar = bars.get(f"09:{minute}")
        if not bar or not valid_price(bar["close"]):
            return None
        vol, cash = bar["vol"], bar["amount"]
        if not (isfinite(vol) and isfinite(cash) and vol >= 0 and cash >= 0 and bool(vol) == bool(cash)):
            return None
        volume += vol
        amount += cash
    # 09:30 这根也可能包含连续竞价。核对首笔开盘，不要求该分钟收盘等于开盘。
    first = bars["09:30"]
    if (not volume or not first["vol"] or not valid_price(first["open"])
            or abs(first["open"] - opening) > 0.005):
        return None
    fill = bars.get("09:47")
    if not fill or not valid_price(fill["vol"]) or not valid_price(fill["open"]):
        return None
    vwap = amount / volume
    # 历史分钟价格可能存成 float32。还原到分，避免实际平价却判为突破。
    close = round(bars["09:45"]["close"], 2)
    return {"entry_price": round(fill["open"], 2), "vwap": vwap, "close": close,
            "confirmed": close > opening and close > vwap}


def morning_bars(keys):
    """每只股票只加载一次，结果只保留待核日期的早盘分钟。"""
    from datahub.minute_io import load_bars

    groups = defaultdict(set)
    for day, code in keys:
        groups[code].add(day)
    observed = defaultdict(dict)
    for code, dates in groups.items():
        frame = load_bars(code, min(dates), max(dates))
        if frame is None or frame.empty:
            continue
        dt = frame["trade_time"].dt
        frame = frame[(dt.hour == 9) & (dt.minute <= 47)]
        for bar in frame.itertuples():
            day = bar.trade_time.strftime("%Y%m%d")
            if day in dates:
                observed[day, code][bar.trade_time.strftime("%H:%M")] = {
                    k: float(getattr(bar, k)) for k in ("open", "close", "vol", "amount")
                }
    return observed


def enter(day, code, quote, bars, limits):
    """开盘组和延时组独立撮合。开盘涨停不会自动阻止后续回落后的延时交易。"""
    opening, ref = quote.get("open"), quote.get("pre_close")
    price, status = match(day, code, opening, "buy", limits)
    low = valid_price(ref) and price is not None and round(price * 100) < round(ref * 100)
    fills = {"open": (price, status), "low": (price, status) if low or not price else (None, "filter")}
    signal = observe(bars, opening)
    if not signal:
        fills["wait"] = fills["confirm"] = (None, "no_minute")
    else:
        delayed = match(day, code, signal["entry_price"], "buy", limits, "09:46")
        fills["wait"] = delayed
        fills["confirm"] = delayed if signal["confirmed"] else (None, "filter")
    return fills, signal


def exit_order(day, code, days, raw, limits):
    attempts = []
    for future in days[bisect_right(days, day):]:
        opening = raw[future].get(code, {}).get("open")
        price, status = match(future, code, opening, "sell", limits)
        if price:
            return future, price, attempts
        attempts.append([future, status])
    return None, None, attempts


def net_return(day, code, buy, exit_day, sell, factors):
    start = factors[day].get(code)
    end = factors[exit_day].get(code)
    if not valid_price(start) or not valid_price(end):
        raise ValueError(f"{code} {day} 或 {exit_day} 复权因子缺失")
    return (sell * end / (buy * start) - 1) * 100 - round_trip_pct(100_000, code)


def events(keys, days, raw, factors, limits, minutes):
    for (day, code), mentions in sorted(keys.items()):
        quote = raw[day].get(code, {})
        fills, signal = enter(day, code, quote, minutes.get((day, code), {}), limits)
        exit_day, price, deferred = exit_order(day, code, days, raw, limits) if any(
            x[0] for x in fills.values()
        ) else (None, None, [])
        for rule, (buy, status) in fills.items():
            event = {"entry": day, "code": code, "rule": rule, "mentions": mentions, "buy": buy,
                     "status": status, "reference": quote.get("pre_close")}
            if rule in ("wait", "confirm"):
                event["observation"] = signal
            if buy:
                event.update(exit=exit_day, sell=price, deferred=deferred)
                if exit_day is None:
                    event["status"] = "pending"
                    mark = raw[days[-1]].get(code, {}).get("close")
                    if valid_price(mark):
                        event["mark_pct"] = net_return(day, code, buy, days[-1], mark, factors)
                elif day < SPLIT <= exit_day:
                    event["status"] = "purged"
                else:
                    event["status"] = "closed"
                    event["net_pct"] = net_return(day, code, buy, exit_day, price, factors)
            yield event


def summarize(records):
    closed = [row for row in records if row["status"] == "closed"]
    by_day = defaultdict(list)
    for row in closed:
        by_day[row["entry"]].append(row["net_pct"])
    returns = [row["net_pct"] for row in closed]
    daily = sorted(fmean(group) for group in by_day.values())
    pending = [r.get("mark_pct") for r in records if r["status"] == "pending"]
    return {
        "status": dict(Counter(r["status"] for r in records)),
        "n": len(returns),
        "days": len(daily),
        "deferred_exits": sum(bool(r["deferred"]) for r in closed),
        "win_pct": fmean(x > 0 for x in returns) * 100 if returns else None,
        "mean_pct": fmean(returns) if returns else None,
        "daily_pct": fmean(daily) if daily else None,
        "drop_best_day_pct": fmean(daily[:-1]) if len(daily) >= 2 else None,
        "with_pending_mark_pct": fmean(returns + pending) if None not in pending and (returns or pending) else None,
    }


def qualifies(periods, rule):
    for period in ("early", "late"):
        group = periods[period]
        result = group[rule]
        if result["n"] < 30 or result["days"] < 10 or result["drop_best_day_pct"] <= 0:
            return False
        for base in (("open", "wait") if rule == "confirm" else ("open",)):
            if not group[base]["n"] or any(
                result[k] <= group[base][k] for k in ("win_pct", "mean_pct")
            ):
                return False
    return True


def report(data, title):
    lines = [f"## {title}", "",
             "| 入场段 | 组别 | 完成 | 入场日 | 延卖 | 未退 | 净胜率 | 笔均净收益 | 日等权 | 去最佳日 | 含未退估值笔均 |",
             "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]

    def pct(n):
        return "—" if n is None else f"{n:.3f}%"

    for part, label in PERIODS.items():
        for rule, title in LABELS.items():
            row = data["periods"][part][rule]
            values = [label, title, row["n"], row["days"], row["deferred_exits"],
                      row["status"].get("pending", 0)]
            values += [pct(row[k]) for k in ("win_pct", "mean_pct", "daily_pct", "drop_best_day_pct",
                                             "with_pending_mark_pct")]
            lines.append("| " + " | ".join(map(str, values)) + " |")
    lines += ["", "日等权先在每个入场日内取均值，再给每个有完成事件的日期相同权重。去最佳日按各组自己的最优日期剔除。"
              "末日未退只以最后收盘价扣完整费用估值，缺价则不报该列。", "",
              "### 全期分母", "", "各组均从同一批去重提及出发。结果单位为事件数。", "",
              "| 组别 | 条件不符 | 分钟不足 | 无开盘价 | 涨停 | 停牌 | 无边界 | 跨界 | 未退 | 完成 |",
              "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for rule, title in LABELS.items():
        status = data["periods"]["all"][rule]["status"]
        cells = [str(status.get(k, 0)) for k in (
            "filter", "no_minute", "no_price", "limit", "halt", "no_bounds", "purged", "pending", "closed"
        )]
        lines.append(f"| {title} | " + " | ".join(cells) + " |")
    lines += ["", "### 探索判据", ""]
    for rule, passed in data["qualified"].items():
        lines.append(f"- {LABELS[rule]} {'满足后续复核条件' if passed else '未满足后续复核条件'}。")
    return "\n".join(lines) + "\n"


def evaluate(rows):
    periods = {}
    for part in PERIODS:
        subset = [row for row in rows if part == "all" or (row["entry"] < SPLIT) == (part == "early")]
        periods[part] = {rule: summarize([r for r in subset if r["rule"] == rule]) for rule in LABELS}
    return {"periods": periods, "qualified": {r: qualifies(periods, r) for r in ("low", "confirm")}}


def main():
    allowed, reason = research_allowed(END, "tuning")
    if not allowed:
        raise ValueError(reason)
    source = (KOL / "analysis2.json").read_bytes()
    posts = json.loads(source)["rows"]
    master = load_pickle("data/alt/v7_security_master.pkl")
    if master["through"] < END:
        raise ValueError("证券主表覆盖不足")
    # 缩小原始日线后再加载因子和分钟缓存，控制内存峰值。
    raw = load_pickle(f"data/backtest/cache/marketx_raw_{START}_{END}.pkl")
    days = sorted(day for day in raw if START <= day <= END)
    if not days or days[0] != START or days[-1] != END:
        raise ValueError("日线未覆盖试验区间")
    keys, counts = signal_keys(posts, days, master)
    codes = {full_code(p["full"]) for p in posts if p["personal"] and START <= p["date"] < END}
    for day, quotes in raw.items():
        raw[day] = {c: quotes[c] for c in codes if c in quotes}
    factors = load_pickle("data/adj/adj_factor.pkl")
    old_counts, old = old_replay(posts, raw, factors, master)
    minutes = morning_bars(keys)
    official = OfflineLimits(days)
    rows = list(events(keys, days, raw, factors, official, minutes))
    legacy = list(events(keys, days, raw, factors, LegacyLimits(raw), minutes))
    old_keys = {(r["entry"], r["code"]): (r["exit"], r["net"]) for r in old}
    replayed_keys = {(r["entry"], r["code"]): (r["exit"], r["net_pct"]) for r in legacy
                     if r["rule"] == "open" and r["status"] == "closed"}
    if not counts["unverified"] and old_keys != replayed_keys:
        raise RuntimeError("旧口径逐笔复现不一致，请核对样本和价格边界")
    missing = [r for r in rows if r["rule"] == "open" and r["status"] == "no_bounds"]
    missing_old = Counter(b["status"] for a, b in zip(rows, legacy)
                          if a["rule"] == "open" and a["status"] == "no_bounds")
    data = {
        "start": START, "split": SPLIT, "end": END, "source_sha256": hashlib.sha256(source).hexdigest(),
        "signals": counts, "old_counts": old_counts, "old_stats": old_stats(old),
        "supplement_sha256": {f.name: hashlib.sha256(f.read_bytes()).hexdigest()
                              for f in sorted((OUT / "limits").glob("*.json"))},
        "missing_codes": len({r["code"] for r in missing}), "missing_old_status": missing_old,
        "official": evaluate(rows), "approximation": evaluate(legacy),
    }
    OUT.mkdir(parents=True, exist_ok=True)
    for name, obj in (("summary", data), ("events", rows), ("approximation", legacy)):
        (OUT / f"{name}.json").write_text(
            json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8"
        )
    gap_note = (
        f"正式上下限缺 {data['missing_codes']} 只股票、{len(missing)} 个开盘事件，"
        f"其中旧口径完成 {missing_old['closed']} 笔。"
        if missing else "开盘组没有因缺少官方价格边界被排除的事件。"
    )
    text = (
        "# 旧微博文字提及的买点对照\n\n"
        "2026-12-12 探索。按完成事件计算，早段截至 2026-09-30，后段截至 2026-12-11。"
        "两段均非独立验证。只做离线研究，不接入正式追踪。\n\n"
        f"主板非 ST 个人提及 {counts['eligible_mentions']} 条，无法核实 {counts['unverified']} 条，"
        f"同股同日重复 {counts['duplicates']} 条，最终 {counts['signals']} 个事件。"
        f"{gap_note}本机补充缓存含 {len(data['supplement_sha256'])} 只股票。\n\n"
        + report(data["official"], "逐日官方价格边界和停牌记录")
        + "\n" + report(data["approximation"], "旧口径敏感性对照，涨跌停按参考价 ±10% 近似")
        + "\n假设和限制见仓库 research/blogger/README.md。旧版文字、实时方向台账与实际成交不能合并统计。"
        "原始样本非随机，作者和日期高度聚集，价格模拟未计排队与成交深度。\n"
    )
    (OUT / "report.md").write_text(text, encoding="utf-8")
    print(counts, old_counts, old_stats(old))
    print(text)


if __name__ == "__main__":
    main()
