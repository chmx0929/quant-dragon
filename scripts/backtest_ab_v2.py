#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""P0 全板块全时段复核（高效版）：追涨停 vs 低吸放量。

为什么要重写
------------
第一版逐票调用 `pro.daily(ts_code=..., start/end)`，实测估算需 **16.7 小时**
（480 次/分钟限流下），完全不可用。

本版把数据获取方式反过来：
  ✗ 旧：每个 (票, 日期) 调一次 daily          → 数十万次
  ✓ 新：每个交易日调一次 `daily(trade_date=d)` → 665 次，拿到全市场
       再在本地按 (票, 日期) 索引出 N 日后的价格

请求量从 ~48 万次降到 ~2000 次（含行情/基本面/涨停/成分），可在一小时内完成。

关键正确性保证
--------------
- 用 `daily` 的**不复权收盘价**计算相对收益：因为买卖都在相近时间，
  分红送转影响极小；且全样本一致口径更重要。
  （若严格起见，可用 adj_factor 复权，但会再翻倍请求量；此处已注明局限）
- 分组只用「信号日当日及之前」信息 → 无未来函数
- 收益口径：信号日 T → T+1 开盘买入 → T+1+N 收盘卖出

市场环境分层
------------
用上证指数 vs MA20 + MA20 斜率，把每个信号日标为 up(上行)/down(下行)/range(震荡)，
分别统计 A/B 表现。这是必要的：若差异在牛熊下不一致，结论必须加限定条件。
"""
from __future__ import annotations

import hashlib
import json
import pickle
import statistics
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config.settings import DATA_DIR, MAIN_BOARD_PREFIX  # noqa: E402

RESULT_DIR = DATA_DIR / "backtest"
CACHE_DIR = RESULT_DIR / "cache"
RESULT_DIR.mkdir(parents=True, exist_ok=True)
CACHE_DIR.mkdir(parents=True, exist_ok=True)


def _pro():
    from datahub.rate_limit import get_pro
    return get_pro()


def _tstat(xs: list[float]) -> float:
    n = len(xs)
    if n < 3:
        return 0.0
    m = statistics.mean(xs)
    sd = statistics.stdev(xs)
    return m / (sd / (n ** 0.5)) if sd else 0.0


def _ttest2(a: list[float], b: list[float]) -> float:
    if len(a) < 3 or len(b) < 3:
        return 0.0
    ma, mb = statistics.mean(a), statistics.mean(b)
    va, vb = statistics.variance(a) / len(a), statistics.variance(b) / len(b)
    denom = (va + vb) ** 0.5
    return (ma - mb) / denom if denom else 0.0


def _stat(name: str, xs: list[float]) -> dict:
    if not xs:
        return {"group": name, "n": 0}
    s = sorted(xs)
    return {
        "group": name, "n": len(xs),
        "mean": round(statistics.mean(xs), 3),
        "median": round(statistics.median(xs), 3),
        "stdev": round(statistics.stdev(xs), 3) if len(xs) > 1 else 0.0,
        "win_rate": round(100 * sum(1 for x in xs if x > 0) / len(xs), 1),
        "p25": round(s[int(len(s) * 0.25)], 2),
        "p75": round(s[int(len(s) * 0.75)], 2),
        "p90": round(s[int(len(s) * 0.90)], 2),
        "t_stat": round(_tstat(xs), 2),
    }


def _stable_sample(pop, k: int) -> list[str]:
    """确定性抽样：与进程哈希种子无关，且不偏向 ts_code 前缀。

    ★ 修正：原先写的是 `list(some_set)[:k]`。Python 的字符串哈希每进程随机化
      （PYTHONHASHSEED），同一个 set 在不同运行里迭代顺序不同 ⇒ 每次回测抽到的子样本
      都不一样，结论**不可复现**。直接改 `sorted()[:k]` 虽然可复现，但 ts_code 的字典序
      与交易所/板块强相关（000xxx 恒排在 600xxx 之前），会引入系统性偏差。
      这里用"按 sha1 稳定排序后取前 k 个"——既可复现，又与代码前缀无关。
    """
    items = list(pop)
    if len(items) <= k:
        return sorted(items)
    items.sort(key=lambda c: hashlib.sha1(str(c).encode("utf-8")).hexdigest())
    return sorted(items[:k])


def load_market(pro, days: list[str]) -> dict:
    """按交易日批量拉取全市场行情，并做磁盘缓存。

    返回 {trade_date: {ts_code: {close, open, pct_chg, turnover_rate}}}
    """
    cache_f = CACHE_DIR / f"market_{days[0]}_{days[-1]}.pkl"
    if cache_f.exists():
        try:
            with cache_f.open("rb") as f:
                d = pickle.load(f)
            if len(d) >= len(days) * 0.9:
                print(f"[bt] 命中行情缓存 {cache_f.name}（{len(d)} 天）", file=sys.stderr)
                return d
        except Exception:  # noqa: BLE001
            pass

    out: dict[str, dict] = {}
    for i, d in enumerate(days):
        try:
            dl = pro.daily(trade_date=d)
            bs = pro.daily_basic(trade_date=d)
        except Exception as e:  # noqa: BLE001
            print(f"[bt] {d} 行情失败: {str(e)[:60]}", file=sys.stderr)
            continue
        if not len(dl):
            continue
        m = {}
        tor_map = {}
        if len(bs):
            tor_map = {str(r["ts_code"]): float(r.get("turnover_rate") or 0)
                       for _, r in bs.iterrows()}
        for _, r in dl.iterrows():
            c = str(r["ts_code"])
            m[c] = {
                "open": float(r["open"]), "close": float(r["close"]),
                "pct_chg": float(r.get("pct_chg") or 0),
                "turnover_rate": tor_map.get(c, 0.0),
            }
        out[d] = m
        if (i + 1) % 100 == 0:
            print(f"[bt] 行情已拉 {i + 1}/{len(days)} 天", file=sys.stderr)
    try:
        with cache_f.open("wb") as f:
            pickle.dump(out, f)
    except Exception:  # noqa: BLE001
        pass
    return out


def load_limits(pro, days: list[str]) -> dict:
    """按交易日拉涨停名单。返回 {date: set(codes)}"""
    cache_f = CACHE_DIR / f"limits_{days[0]}_{days[-1]}.pkl"
    if cache_f.exists():
        try:
            with cache_f.open("rb") as f:
                d = pickle.load(f)
            if len(d) >= len(days) * 0.9:
                print(f"[bt] 命中涨停缓存（{len(d)} 天）", file=sys.stderr)
                return d
        except Exception:  # noqa: BLE001
            pass
    out: dict[str, set] = {}
    for i, d in enumerate(days):
        try:
            df = pro.limit_list_d(trade_date=d, limit_type="U")
            out[d] = set(str(c) for c in df["ts_code"]) if len(df) else set()
        except Exception:  # noqa: BLE001
            out[d] = set()
        if (i + 1) % 100 == 0:
            print(f"[bt] 涨停已拉 {i + 1}/{len(days)} 天", file=sys.stderr)
    try:
        with cache_f.open("wb") as f:
            pickle.dump(out, f)
    except Exception:  # noqa: BLE001
        pass
    return out


def pick_themes(pro, min_members: int = 20, max_members: int = 200,
                max_themes: int = 40) -> list[tuple[str, str, int]]:
    try:
        df = pro.ths_index()
    except Exception:  # noqa: BLE001
        return []
    if not len(df):
        return []
    if "type" in df.columns:
        df = df[df["type"].astype(str) == "N"]
    concept = df[df["ts_code"].astype(str).str[:3].isin(["885", "886", "881", "884"])]
    out = []
    for _, r in concept.iterrows():
        n = int(r.get("count") or 0)
        if min_members <= n <= max_members:
            out.append((str(r["ts_code"]), str(r["name"]), n))
    out.sort(key=lambda x: -x[2])
    return out[:max_themes]


def members_of(pro, ths_code: str, cache: dict) -> set[str]:
    if ths_code in cache:
        return cache[ths_code]
    try:
        df = pro.ths_member(ts_code=ths_code)
        s = set(str(c) for c in df["con_code"]) if len(df) else set()
    except Exception:  # noqa: BLE001
        s = set()
    cache[ths_code] = s
    return s


def market_regime(pro, days: list[str], ma_win: int = 20) -> dict[str, str]:
    try:
        df = pro.index_daily(ts_code="000001.SH",
                             start_date=days[0], end_date=days[-1])
    except Exception:  # noqa: BLE001
        return {}
    if not len(df):
        return {}
    df = df.sort_values("trade_date").reset_index(drop=True)
    closes = [float(x) for x in df["close"]]
    dates = [str(x) for x in df["trade_date"]]
    out: dict[str, str] = {}
    for i in range(len(dates)):
        if i < ma_win + 5:
            out[dates[i]] = "unknown"
            continue
        ma = sum(closes[i - ma_win + 1:i + 1]) / ma_win
        ma_prev = sum(closes[i - ma_win - 4:i - 4]) / ma_win
        c = closes[i]
        if c > ma and ma > ma_prev:
            out[dates[i]] = "up"
        elif c < ma and ma < ma_prev:
            out[dates[i]] = "down"
        else:
            out[dates[i]] = "range"
    return out


def run(start: str = "20240101", end: str = "20260929",
        hold_days: int = 5, min_limit: int = 3, max_themes: int = 40,
        per_theme_cap: int = 8) -> dict:
    pro = _pro()
    cal = pro.trade_cal(exchange="SSE", start_date=start, end_date=end)
    days = sorted(str(d) for d in cal[cal["is_open"] == 1]["cal_date"])
    print(f"[bt] 交易日 {len(days)} 天 {days[0]}~{days[-1]}", file=sys.stderr)

    mkt = load_market(pro, days)
    lims = load_limits(pro, days)
    days = [d for d in days if d in mkt]
    print(f"[bt] 有效行情日 {len(days)} 天", file=sys.stderr)

    themes = pick_themes(pro, max_themes=max_themes)
    print(f"[bt] 板块池 {len(themes)} 个", file=sys.stderr)
    mcache: dict[str, set] = {}
    th_members = {}
    for code, name, _n in themes:
        s = {c for c in members_of(pro, code, mcache)
             if c.split(".")[0][:3] in MAIN_BOARD_PREFIX}
        if len(s) >= 10:
            th_members[name] = s
    print(f"[bt] 有效板块（主板成分>=10）{len(th_members)} 个", file=sys.stderr)

    regime = market_regime(pro, days)

    def fwd(c: str, i: int, n: int) -> float | None:
        """i 是信号日在 days 中的下标。T+1 开盘买 → T+1+n 收盘卖。"""
        bi, si = i + 1, i + 1 + n
        if si >= len(days):
            return None
        bd, sd = days[bi], days[si]
        mb = mkt.get(bd, {}).get(c)
        ms = mkt.get(sd, {}).get(c)
        if not mb or not ms:
            return None
        b, s = mb["open"], ms["close"]
        return (s / b - 1) * 100 if b else None

    A, B, C = [], [], []
    by_theme: dict[str, dict] = defaultdict(lambda: {"A": [], "B": []})
    by_year: dict[str, dict] = defaultdict(lambda: {"A": [], "B": []})
    by_regime: dict[str, dict] = defaultdict(lambda: {"A": [], "B": []})

    n_signal_days = 0
    last_i = len(days) - hold_days - 2
    for i in range(last_i):
        d = days[i]
        lim = lims.get(d) or set()
        if not lim:
            continue
        q = mkt[d]
        year, reg = d[:4], regime.get(d, "unknown")
        day_sig = 0
        for th_name, mem in th_members.items():
            th_lim = lim & mem
            if len(th_lim) < min_limit:
                continue
            day_sig += 1
            # A：启动日已涨停（★ 抽样必须确定性，否则结论不可复现）
            for c in _stable_sample(th_lim, per_theme_cap):
                r = fwd(c, i, hold_days)
                if r is not None:
                    A.append(r); by_theme[th_name]["A"].append(r)
                    by_year[year]["A"].append(r); by_regime[reg]["A"].append(r)
            # B：启动日未涨停 + 涨幅 2~7% + 换手 >=3%
            cand = []
            for c in mem:
                if c in lim:
                    continue
                row = q.get(c)
                if not row:
                    continue
                if 2 <= row["pct_chg"] <= 7 and row["turnover_rate"] >= 3:
                    cand.append(c)
            for c in _stable_sample(cand, per_theme_cap):
                r = fwd(c, i, hold_days)
                if r is not None:
                    B.append(r); by_theme[th_name]["B"].append(r)
                    by_year[year]["B"].append(r); by_regime[reg]["B"].append(r)
            # C：板块等权（前 20 只主板成分），仅前 3 个板块避免重复计算
            if day_sig <= 3:
                rs = [x for x in (fwd(c, i, hold_days)
                                  for c in _stable_sample(mem, 20))
                      if x is not None]
                if rs:
                    C.append(statistics.mean(rs))
        if day_sig:
            n_signal_days += 1
        if (i + 1) % 100 == 0:
            print(f"[bt] 进度 {i + 1}/{last_i} 天  启动日={n_signal_days} "
                  f"A={len(A)} B={len(B)}", file=sys.stderr)

    out = {
        "window": {"start": start, "end": end, "hold_days": hold_days,
                   "min_limit_per_theme": min_limit,
                   "themes_scanned": len(themes),
                   "themes_effective": len(th_members),
                   "signal_days": n_signal_days},
        "groups": [_stat("A_追涨停", A), _stat("B_低吸放量", B),
                   _stat("C_板块等权基准", C)],
        "welch_t_A_vs_B": round(_ttest2(A, B), 2),
        "by_regime": {k: {"A": _stat("A", v["A"]), "B": _stat("B", v["B"]),
                          "welch_t": round(_ttest2(v["A"], v["B"]), 2)}
                      for k, v in sorted(by_regime.items())},
        "by_year": {k: {"A": _stat("A", v["A"]), "B": _stat("B", v["B"]),
                        "welch_t": round(_ttest2(v["A"], v["B"]), 2)}
                    for k, v in sorted(by_year.items())},
        "by_theme": {k: {"A": _stat("A", v["A"]), "B": _stat("B", v["B"])}
                     for k, v in sorted(by_theme.items(),
                                        key=lambda x: -(len(x[1]["A"]) + len(x[1]["B"])))[:20]},
        "raw_counts": {"A": len(A), "B": len(B), "C": len(C)},
        "generated_at": datetime.now().isoformat(timespec="seconds"),
    }
    return out


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="20240101")
    ap.add_argument("--end", default="20260929")
    ap.add_argument("--hold", type=int, default=5)
    ap.add_argument("--min-limit", type=int, default=3)
    ap.add_argument("--themes", type=int, default=40)
    ap.add_argument("--cap", type=int, default=8)
    args = ap.parse_args()

    r = run(args.start, args.end, args.hold, args.min_limit, args.themes, args.cap)
    p = RESULT_DIR / f"ab_v2_{args.start}_{args.end}.json"
    p.write_text(json.dumps(r, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(r, ensure_ascii=False, indent=2))
    print(f"\n[backtest] → {p}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
