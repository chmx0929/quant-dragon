"""以本地静态成分和行情构建展示用波段库，写 artifacts/theme_intraday/core_history_full.json。
未确认波段仅供展示。峰值日和回撤确认日不同，分钟回放另行重建信号当时可用的核心池。"""

from __future__ import annotations

import hashlib
import json
import math
import pickle
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import fmean

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from engine.v7_universe import eligible, stock_name
from research.theme_intraday.library_filter import excluded
from research.theme_intraday.role_rules import RULESET, assign, names

ROOT = Path(__file__).resolve().parents[3]
DATA = ROOT / "data"
OUTPUT = ROOT / "artifacts/theme_intraday/core_history_full.json"
SHANGHAI = timezone(timedelta(hours=8))
SOURCES = (
    "backtest/cache/marketx_live_raw.pkl",
    "adj/adj_factor.pkl",
    "limit/limit_list.pkl",
    "index/sse_daily.pkl",
    "alt/v7_security_master.pkl",
    "ths/ths_member.pkl",
    "ths/ths_index.pkl",
    "ths/ths_daily_full.pkl",
)
THEMES = {
    "886058.TI": "华为昇腾",
    "886100.TI": "DeepSeek概念",
    "886068.TI": "AI视频",
    "886067.TI": "低空经济",
    "885517.TI": "机器人概念",
    "881157.TI": "证券",
}


def load(relative):
    with (DATA / relative).open("rb") as f:
        return pickle.load(f)


def close_time(day):
    return datetime.strptime(day, "%Y%m%d").replace(hour=15, tzinfo=SHANGHAI)


def source_stamps():
    """生成时和正式发布前对照源文件版本，防止同日行情重刷后仍发布旧角色。"""
    files = [*SOURCES]
    if "881157.TI" not in load("ths/ths_daily_full.pkl"):
        files.append("ths/idx_daily.pkl")
    result = {}
    for name in files:
        stat = (DATA / name).stat()
        result[name] = (stat.st_size, stat.st_mtime_ns)
    return result


def sources_digest(stamps):
    return hashlib.sha256(json.dumps(stamps, sort_keys=True).encode()).hexdigest()


def check_after_close(day, stamps):
    """不能让盘中缓存单凭日期一致在收盘后变成合格的日线。"""
    close = close_time(day)
    for path in (
        "backtest/cache/marketx_live_raw.pkl",
        "limit/limit_list.pkl",
        "index/sse_daily.pkl",
        "ths/ths_daily_full.pkl",
        "ths/idx_daily.pkl",
    ):
        if (
            path in stamps
            and datetime.fromtimestamp(stamps[path][1] / 1e9, SHANGHAI) < close
        ):
            raise ValueError(f"{path} 尚无 {day} 收盘后更新证据")


def daily_digest(quotes, factors):
    """原始行情的代码、OHLC、成交额与当日因子，供发布前和盘后原表逐项核对。"""
    if not quotes:
        raise ValueError("当日原价日线为空")
    digest = hashlib.sha256()
    for code, quote in sorted(quotes.items()):
        fields = [
            float(quote.get(k) or 0) for k in ("open", "high", "low", "close", "amount")
        ]
        op, hi, lo, cl, amount = fields
        if not (
            all(map(math.isfinite, fields))
            and 0 < lo <= min(op, cl)
            and max(op, cl) <= hi
            and amount >= 0
        ):
            raise ValueError(f"{code} 原价日线无效")
        if quote.get("amount") is None:
            raise ValueError(f"{code} 原价日线缺少成交额")
        factor = factors.get(code)
        if not factor or not math.isfinite(factor) or factor <= 0:
            raise ValueError(f"{code} 缺少有效复权因子")
        digest.update(
            json.dumps([code, fields, float(factor)], allow_nan=False).encode()
        )
    return digest.hexdigest()


def check_session(market, benchmark, now):
    """本地波段库以原价日线末日为截点。最新交易日另在正式发布前用交易所日历确认。"""
    day = market.days[-1]
    if now < close_time(day):
        raise ValueError("收盘前禁止使用当日未完成日线构建核心票库")
    close = (benchmark.get(day) or {}).get("close")
    if not close or not math.isfinite(close) or close <= 0 or max(benchmark) != day:
        raise ValueError(f"{day} 上证指数与原价日线未对齐")
    if market.master["through"] < day:
        raise ValueError(f"{day} 证券主表过期")
    raw = market.raw[day]
    fingerprint = daily_digest(raw, market.factors.get(day, {}))
    limits = market.limit_up.get(day)
    if not limits or not limits.issubset(raw):
        raise ValueError(f"{day} 涨停池缺失或和原价日线不一致")
    return {"daily_sha256": fingerprint, "stocks": len(raw), "limit_up": sorted(limits)}


def check_indices(day, ends, prior_codes):
    """只校验参与核心票库的指数。允许出现新主题，缺少已覆盖的主题需先核对。"""
    missing = sorted(set(prior_codes) - ends.keys())
    stale = sorted(code for code, last in ends.items() if last != day)
    if not ends or missing or stale:
        raise ValueError(
            f"{day} 主题指数日线不完整，缺少 {missing[:10]}，未对齐 {stale[:10]}"
        )


def episodes(dates, closes):
    """启动 10%，回撤 7% 确认。峰值涨幅至少 15%，低点到峰值至少 3 个交易日。"""
    low = 0
    peak = None
    for i, price in enumerate(closes):
        if peak is None:
            if price < closes[low]:
                low = i
            elif price >= closes[low] * 1.10 - 1e-9:
                peak = i
        elif price > closes[peak]:
            peak = i
        elif price <= closes[peak] * 0.93 + 1e-9:
            if peak - low >= 2 and closes[peak] >= closes[low] * 1.15 - 1e-9:
                yield dates[low], dates[peak], closes[peak] / closes[low] - 1, dates[i]
            low, peak = i, None
    if (
        peak is not None
        and peak - low >= 2
        and closes[peak] >= closes[low] * 1.15 - 1e-9
    ):
        yield dates[low], dates[peak], closes[peak] / closes[low] - 1, None


def indices():
    series = load("ths/ths_daily_full.pkl")
    # 全量概念文件可能不含行业指数，证券使用同一代码的 THS 行业日线。
    if "881157.TI" not in series:
        quotes = load("ths/idx_daily.pkl").get("881157.TI", {})
        days = sorted(quotes)
        if days:
            series["881157.TI"] = {
                "dates": days,
                "close": [quotes[d]["close"] for d in days],
                "name": "证券",
            }
    release = {
        x["ts_code"]: x["list_date"]
        for x in load("ths/ths_index.pkl")
        if x.get("list_date")
    }
    for code, data in series.items():
        if code not in release:
            continue
        # 同名指数可能对应不同市场，始终用代码匹配发布日期与成员。
        prices = {
            d: p
            for d, p in zip(data["dates"], data["close"], strict=True)
            if d >= release[code] and p and math.isfinite(p) and p > 0
        }
        dates = sorted(prices)
        yield (
            code,
            data["name"],
            prices,
            list(episodes(dates, [prices[d] for d in dates])),
        )


class Market:
    def __init__(self):
        self.master = load("alt/v7_security_master.pkl")
        self.raw = load("backtest/cache/marketx_live_raw.pkl")
        self.days = sorted(self.raw)
        self.index = {d: i for i, d in enumerate(self.days)}
        if self.master["through"] < self.days[-1]:
            raise ValueError("证券主表落后于原价行情，不能按当前名称回填")
        self.factors = load("adj/adj_factor.pkl")
        self.limit_up = {
            d: {row["ts_code"] for row in rows if row.get("limit") == "U"}
            for d, rows in load("limit/limit_list.pkl").items()
        }

    def adjusted(self, code, day):
        raw = self.raw[day].get(code, {}).get("close")
        factor = self.factors.get(day, {}).get(code)
        return raw * factor if raw and factor and raw > 0 and factor > 0 else None

    def roles(self, members, start, peak, move):
        i, j = self.index[start], self.index[peak]
        stats = []
        for code in sorted(set(members)):
            if not eligible(self.master, code, start) or not eligible(
                self.master, code, peak
            ):
                continue
            base = self.adjusted(code, start)
            if not base or not self.adjusted(code, peak):
                continue
            maximum, first, limits = base, None, []
            previous, surge = base, 0.0
            for day in self.days[i + 1 : j + 1]:
                p = self.adjusted(code, day)
                if not p:
                    continue
                maximum = max(maximum, p)
                surge = max(surge, p / previous - 1)
                previous = p
                if not first and p >= base * (1 + max(0.03, move / 2)) - 1e-9:
                    first = day
                if code in self.limit_up.get(day, ()):
                    limits.append(day)
            amounts = [
                v
                for d in self.days[max(i - 20, 0) : i]
                if (v := self.raw[d].get(code, {}).get("amount")) and v > 0
            ]
            stats.append(
                dict(
                    code=code,
                    name=stock_name(self.master, code, peak),
                    first=first,
                    gain=maximum / base - 1,
                    end_gain=previous / base - 1,
                    surge=surge,
                    avg_amt=fmean(amounts) if amounts else 0,
                    first_limit=limits[0] if limits else None,
                    limit_count=len(limits),
                )
            )
        # 一轮可有多个同类角色，一票也能同时占多个角色。仅下单阶段按证券去重。
        return [
            dict(role=label, **record)
            for record, mask in zip(stats, assign(stats, move), strict=True)
            for label in names(mask)
        ]

    def history(self, code, name, waves, members):
        for start, peak, gain, confirmed in waves:
            if start not in self.index or peak not in self.index:
                continue
            cores = self.roles(members(start), start, peak, gain)
            if cores:
                yield dict(
                    theme=name,
                    code=code,
                    start=start,
                    peak=peak,
                    confirmed=confirmed,
                    index_gain=gain,
                    cores=cores,
                )


def main(destination=None):
    """默认更新周更历史文件。离线研究可显式指定独立目标，不刷新已发布表。"""
    output = OUTPUT if destination is None else Path(destination)
    started = datetime.now(SHANGHAI)
    stamps = source_stamps()
    market = Market()
    day = market.days[-1]
    checks = check_session(market, load("index/sse_daily.pkl"), started)
    check_after_close(day, stamps)
    members = load("ths/ths_member.pkl")
    catalog = load("ths/ths_index.pkl")
    types = {row["ts_code"]: row.get("type") for row in catalog}
    labels = {row["ts_code"]: row.get("name") for row in catalog}
    previous_path = output if output.exists() else OUTPUT
    previous = json.loads(previous_path.read_bytes()) if previous_path.exists() else {}
    if previous.get("through", "") > day:
        raise ValueError("禁止用更早的原价行情覆盖新核心票历史")
    prior = previous.get("checks", {}).get("index_closes")
    if prior is not None:
        # 规则收窄可移除已明确排除的代码。若代码整个消失，仍要报缺失。
        prior = [
            c for c in prior if not labels.get(c) or not excluded(labels[c], c, types)
        ]
    if prior is None:
        prior = {
            r["code"]
            for r in previous.get("rows", [])
            if not excluded(r["theme"], r["code"], types)
        }
    rows, ends, closes = [], {}, {}
    for code, name, prices, waves in indices():
        if len(members.get(code, [])) >= 5 and not excluded(name, code, types):
            ends[code] = max(prices, default="")
            closes[code] = prices.get(day)
            rows.extend(market.history(code, name, waves, lambda _, c=code: members[c]))
    check_indices(day, ends, prior)
    if source_stamps() != stamps:
        raise ValueError("构建期间输入文件已变更，保留原波段库，请重跑")
    checks.update(
        index_closes=closes,
        sources=sources_digest(stamps),
        started_at=started.isoformat(),
    )
    rows.sort(key=lambda x: (x["theme"], x["code"], x["start"]))
    if not rows:
        raise ValueError("核心票为空，保留原缓存")
    output.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "through": day,
        "membership": "static",
        "ruleset": RULESET,
        "checks": checks,
        "rows": rows,
    }
    tmp = output.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    tmp.replace(output)
    print(
        "episodes",
        len(rows),
        "confirmed",
        sum(bool(r["confirmed"]) for r in rows),
        "themes",
        len({r["theme"] for r in rows}),
        str(output),
    )


if __name__ == "__main__":
    main()
