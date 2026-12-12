"""以本地静态成分和行情构建展示用波段库，写 artifacts/theme_intraday/core_history_full.json。
未确认波段仅供展示。峰值日和回撤确认日不同，分钟回放另行重建信号当时可用的核心池。"""

from __future__ import annotations

import json
import pickle
import sys
from pathlib import Path
from statistics import fmean

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from engine.v7_universe import eligible, stock_name

ROOT = Path(__file__).resolve().parents[3]
DATA = ROOT / "data"
OUTPUT = ROOT / "artifacts/theme_intraday/core_history_full.json"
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
    if peak is not None and peak - low >= 2 and closes[peak] >= closes[low] * 1.15 - 1e-9:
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
    release = {x["ts_code"]: x["list_date"] for x in load("ths/ths_index.pkl") if x.get("list_date")}
    for code, data in series.items():
        if code not in release:
            continue
        # 同名指数可能对应不同市场，始终用代码匹配发布日期与成员。
        prices = {
            d: p
            for d, p in zip(data["dates"], data["close"], strict=True)
            if d >= release[code] and p and p > 0
        }
        dates = sorted(prices)
        yield code, data["name"], prices, list(episodes(dates, [prices[d] for d in dates]))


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

    def roles(self, members, start, peak):
        i, j = self.index[start], self.index[peak]
        stats = []
        for code in sorted(set(members)):
            if not eligible(self.master, code, start) or not eligible(self.master, code, peak):
                continue
            base = self.adjusted(code, start)
            if not base or not self.adjusted(code, peak):
                continue
            maximum, first, limits = base, None, []
            for day in self.days[i : j + 1]:
                p = self.adjusted(code, day)
                if not p:
                    continue
                maximum = max(maximum, p)
                if not first and p >= base * 1.10 - 1e-9:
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
                    avg_amt=fmean(amounts) if amounts else 0,
                    first_limit=limits[0] if limits else None,
                    limit_count=len(limits),
                )
            )
        if len(stats) < 3:
            return []
        leader = min(stats, key=lambda s: (-s["gain"], s["first"] or "99999999"))
        middle = max(stats, key=lambda s: s["avg_amt"])
        flex = max((s for s in stats if s not in (leader, middle)), key=lambda s: s["gain"])
        front = min((s for s in stats if s["first_limit"]), key=lambda s: s["first_limit"], default=None)
        seen, roles = set(), []
        for label, record in [("龙头", leader), ("中军", middle), ("弹性", flex), ("前排", front)]:
            if record and record["code"] not in seen:
                roles.append(dict(role=label, **record))
                seen.add(record["code"])
        return roles

    def history(self, code, name, waves, members):
        for start, peak, gain, confirmed in waves:
            if start not in self.index or peak not in self.index:
                continue
            cores = self.roles(members(start), start, peak)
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


def main():
    market = Market()
    members = load("ths/ths_member.pkl")
    rows = []
    for code, name, _, waves in indices():
        if len(members.get(code, [])) >= 5:
            rows.extend(market.history(code, name, waves, lambda _, c=code: members[c]))
    rows.sort(key=lambda x: (x["theme"], x["code"], x["start"]))
    if not rows:
        raise ValueError("核心票为空，保留原缓存")
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    payload = {"through": market.days[-1], "membership": "static", "rows": rows}
    tmp = OUTPUT.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    tmp.replace(OUTPUT)
    print(
        "episodes",
        len(rows),
        "confirmed",
        sum(bool(r["confirmed"]) for r in rows),
        "themes",
        len({r["theme"] for r in rows}),
        str(OUTPUT),
    )


if __name__ == "__main__":
    main()
