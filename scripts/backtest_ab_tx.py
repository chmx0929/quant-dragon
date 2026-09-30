#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""P0-2 可交易性约束回测：把「理论收益」压成「实盘可执行收益」。

为什么必须做
------------
v2 全样本显示 B（低吸放量）显著优于 A（追涨停）—— 但那是**理想口径**：
只要 T+1 开盘有价就假设能买到、T+1+5 收盘有价就假设能卖掉。

实盘里至少四个摩擦会让它打折，甚至反转：
  1. **一字涨停买不进**：T+1 开盘即涨停封死（open==high==low），挂单排不上。
     这对 A 组（追涨停）伤害最大 —— 强的那部分标的恰恰买不到 ⇒ 幸存者偏差的反面。
  2. **一字跌停卖不出**：T+1+5 收盘跌停封死，卖不掉，实际要拖到下一日 ⇒ 收益更差。
  3. **流动性不足**：成交额太小（< 5000 万），冲击成本高、滑点大。
  4. **ST / 停牌**：本回测已限定主板非 ST 前缀，停牌日无行情自然被剔除。

口径设计（三档）
----------------
- **理想口径 (ideal)**：v2 原样，不做任何过滤（= 上界，不可实现）
- **可执行口径 (exec)**：剔除「T+1 买入日一字涨停」+「T+1+5 卖出日一字跌停」+ 流动性不足
- **保守口径 (conservative)**：在 exec 基础上，对剩余样本扣固定滑点（单边 0.15%，合计 0.3%）

★ 关键判据：如果 B−A 的优势在 exec 口径下仍显著，结论才真的可用。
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

MIN_AMOUNT = 50_000.0      # 成交额门槛：tushare daily.amount 单位为「千元」，50000 千元 = 5000 万元
SLIPPAGE_PCT = 0.30        # 双边滑点+冲击成本估算（%）
ONE_WORD_TOL = 0.005       # 一字板判定容差（0.5%）：|open-high|/open 与 |open-low|/open 均小于它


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
      都不一样，结论**不可复现**。这里用"按 sha1 稳定排序后取前 k 个"——可复现且无前缀偏差。
    """
    items = list(pop)
    if len(items) <= k:
        return sorted(items)
    items.sort(key=lambda c: hashlib.sha1(str(c).encode("utf-8")).hexdigest())
    return sorted(items[:k])


def load_market(pro, days: list[str]) -> dict:
    """按交易日批量拉全市场，含 amount / high / low（可交易性判定所需）。

    与 v2 的 market_*.pkl 分开缓存，避免破坏已有缓存。
    """
    cache_f = CACHE_DIR / f"marketx_{days[0]}_{days[-1]}.pkl"
    if cache_f.exists():
        try:
            with cache_f.open("rb") as f:
                d = pickle.load(f)
            if len(d) >= len(days) * 0.9:
                print(f"[tx] 命中行情缓存（{len(d)} 天）", file=sys.stderr)
                return d
        except Exception:  # noqa: BLE001
            pass

    out: dict[str, dict] = {}
    for i, d in enumerate(days):
        try:
            dl = pro.daily(trade_date=d)
            bs = pro.daily_basic(trade_date=d, fields="ts_code,turnover_rate,circ_mv")
        except Exception as e:  # noqa: BLE001
            print(f"[tx] {d} 失败: {str(e)[:60]}", file=sys.stderr)
            continue
        if not len(dl):
            continue
        tor, cmv = {}, {}
        if len(bs):
            tor = {str(r["ts_code"]): float(r.get("turnover_rate") or 0)
                   for _, r in bs.iterrows()}
            cmv = {str(r["ts_code"]): float(r.get("circ_mv") or 0)
                   for _, r in bs.iterrows()}
        m = {}
        for _, r in dl.iterrows():
            c = str(r["ts_code"])
            m[c] = {
                "open": float(r["open"]), "high": float(r["high"]),
                "low": float(r["low"]), "close": float(r["close"]),
                "pre_close": float(r.get("pre_close") or 0),
                "pct_chg": float(r.get("pct_chg") or 0),
                "amount": float(r.get("amount") or 0),
                "turnover_rate": tor.get(c, 0.0),
                "circ_mv": cmv.get(c, 0.0),
            }
        out[d] = m
        if (i + 1) % 100 == 0:
            print(f"[tx] 行情已拉 {i + 1}/{len(days)} 天", file=sys.stderr)
    try:
        with cache_f.open("wb") as f:
            pickle.dump(out, f)
    except Exception:  # noqa: BLE001
        pass
    return out


def load_limits(pro, days: list[str]) -> dict:
    """涨停(U) + 跌停(D) 名单。一字板需靠行情 high/low 自判。"""
    cache_f = CACHE_DIR / f"limits_{days[0]}_{days[-1]}.pkl"
    if cache_f.exists():
        try:
            with cache_f.open("rb") as f:
                d = pickle.load(f)
            if len(d) >= len(days) * 0.9:
                print(f"[tx] 命中涨停缓存（{len(d)} 天）", file=sys.stderr)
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
            print(f"[tx] 涨停已拉 {i + 1}/{len(days)} 天", file=sys.stderr)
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


def _is_one_word(row: dict) -> bool:
    """一字板：open≈high≈low（全天几乎一个价）。"""
    o = row.get("open") or 0
    if o <= 0:
        return False
    h, l = row.get("high") or 0, row.get("low") or 0
    return (abs(h - o) / o <= ONE_WORD_TOL) and (abs(o - l) / o <= ONE_WORD_TOL)


def _find_sell_day(mkt: dict, days: list[str], c: str, start_idx: int,
                   max_extend: int = 10) -> tuple[int, float, int] | None:
    """从 start_idx 起找第一个「可卖出」的交易日（非一字跌停）。

    返回 (day_index, close, extended_days)；找不到返回 None。
    ★ 这是严格卖出端的核心：一字跌停当天卖不掉，必须顺延到下一个可卖日，
      而不是简单剔除（剔除 = 假装没这笔交易 = 偏乐观）。
    """
    for k in range(max_extend + 1):
        di = start_idx + k
        if di >= len(days):
            return None
        row = mkt.get(days[di], {}).get(c)
        if not row:
            continue
        # 一字跌停 → 卖不出，继续顺延
        if _is_one_word(row) and (row.get("pct_chg") or 0) < 0:
            continue
        return di, row["close"], k
    return None


def run(start: str = "20240101", end: str = "20260929",
        hold_days: int = 5, min_limit: int = 3, max_themes: int = 40,
        per_theme_cap: int = 8, min_amount: float = MIN_AMOUNT,
        slippage: float = SLIPPAGE_PCT) -> dict:
    pro = _pro()
    cal = pro.trade_cal(exchange="SSE", start_date=start, end_date=end)
    days = sorted(str(d) for d in cal[cal["is_open"] == 1]["cal_date"])
    print(f"[tx] 交易日 {len(days)} 天 {days[0]}~{days[-1]}", file=sys.stderr)

    mkt = load_market(pro, days)
    lims = load_limits(pro, days)
    days = [d for d in days if d in mkt]
    print(f"[tx] 有效行情日 {len(days)} 天", file=sys.stderr)

    themes = pick_themes(pro, max_themes=max_themes)
    mcache: dict[str, set] = {}
    th_members = {}
    for code, name, _n in themes:
        s = {c for c in members_of(pro, code, mcache)
             if c.split(".")[0][:3] in MAIN_BOARD_PREFIX}
        if len(s) >= 10:
            th_members[name] = s
    print(f"[tx] 有效板块 {len(th_members)} 个", file=sys.stderr)

    regime = market_regime(pro, days)

    # 四档口径分别累积
    # ideal : 不过滤
    # exec  : 剔除一字涨停买不进 + 流动性不足；卖不掉的一字跌停**剔除**（旧，偏乐观）
    # strict: 同 exec，但卖不掉的一字跌停**顺延到下一个可卖日**（严格，本轮回补）
    # cons  : strict 基础上再扣滑点
    buckets = {k: {"A": [], "B": [], "C": []} for k in ("ideal", "exec", "strict", "cons")}
    rejects = {"A_one_word": 0, "B_one_word": 0, "sell_one_word_exec": 0,
               "sell_extended": 0, "extend_days_sum": 0,
               "illiquid": 0, "A_total": 0, "B_total": 0}
    by_regime_strict: dict[str, dict] = defaultdict(lambda: {"A": [], "B": []})

    def trade(c: str, i: int, n: int) -> dict | None:
        """评估一笔交易，同时给出 exec（剔除）与 strict（顺延）两种口径的收益。

        返回 {ret, ret_strict, buy_ok, sell_one_word, extended, illiquid}
        - ret          : 理想收益（忽略一切摩擦）
        - ret_strict   : 卖不掉时顺延到下一个可卖日的收益（严格）
        - buy_ok       : 买入日是否可买入（非一字涨停）
        - illiquid     : 买入日是否流动性不足
        """
        bi, si = i + 1, i + 1 + n
        if bi >= len(days):
            return None
        bd = days[bi]
        mb = mkt.get(bd, {}).get(c)
        if not mb:
            return None
        b = mb["open"]
        if not b:
            return None

        buy_ok = not (_is_one_word(mb) and (mb.get("pct_chg") or 0) > 0)
        illiquid = (mb.get("amount") or 0) < min_amount

        # 理想：直接看 T+1+n 收盘
        ms = mkt.get(days[si], {}).get(c) if si < len(days) else None
        ret = (ms["close"] / b - 1) * 100 if ms else None

        # 严格：从 T+1+n 起找第一个可卖日
        sell_one_word = bool(ms and _is_one_word(ms) and (ms.get("pct_chg") or 0) < 0)
        extended, ret_strict = 0, ret
        if si < len(days):
            got = _find_sell_day(mkt, days, c, si)
            if got is None:
                ret_strict = ret          # 无法顺延（超期/退市）→ 退回理想值并计入风险
            else:
                _, sc, extended = got
                ret_strict = (sc / b - 1) * 100
        return {"ret": ret, "ret_strict": ret_strict, "buy_ok": buy_ok,
                "sell_one_word": sell_one_word, "extended": extended,
                "illiquid": illiquid}

    def acc(group: str, t: dict, reg: str) -> None:
        """把一个 trade 结果按四档口径累积。"""
        if t is None or t["ret"] is None:
            return
        rejects[f"{group}_total"] += 1
        buckets["ideal"][group].append(t["ret"])
        if not t["buy_ok"]:
            rejects[f"{group}_one_word"] += 1
            return
        if t["illiquid"]:
            rejects["illiquid"] += 1
            return
        # exec：卖不掉就剔除（旧口径，偏乐观）
        if not t["sell_one_word"]:
            buckets["exec"][group].append(t["ret"])
        else:
            rejects["sell_one_word_exec"] += 1
        # strict：卖不掉就顺延
        buckets["strict"][group].append(t["ret_strict"])
        buckets["cons"][group].append(t["ret_strict"] - slippage)
        by_regime_strict[reg][group].append(t["ret_strict"])
        if t["sell_one_word"]:
            rejects["sell_extended"] += 1
            rejects["extend_days_sum"] += t["extended"]

    n_signal_days = 0
    last_i = len(days) - hold_days - 2
    for i in range(last_i):
        d = days[i]
        lim = lims.get(d) or set()
        if not lim:
            continue
        q = mkt[d]
        reg = regime.get(d, "unknown")
        day_sig = 0
        for th_name, mem in th_members.items():
            th_lim = lim & mem
            if len(th_lim) < min_limit:
                continue
            day_sig += 1
            # A：启动日已涨停（★ 抽样必须确定性，否则结论不可复现）
            for c in _stable_sample(th_lim, per_theme_cap):
                acc("A", trade(c, i, hold_days), reg)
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
                acc("B", trade(c, i, hold_days), reg)
            # C：板块等权
            if day_sig <= 3:
                rs_ideal, rs_strict = [], []
                for c in _stable_sample(mem, 20):
                    t = trade(c, i, hold_days)
                    if t is None or t["ret"] is None:
                        continue
                    rs_ideal.append(t["ret"])
                    if t["buy_ok"] and not t["illiquid"]:
                        rs_strict.append(t["ret_strict"])
                if rs_ideal:
                    buckets["ideal"]["C"].append(statistics.mean(rs_ideal))
                if rs_strict:
                    buckets["strict"]["C"].append(statistics.mean(rs_strict))
                    buckets["exec"]["C"].append(statistics.mean(rs_strict))
                    buckets["cons"]["C"].append(statistics.mean(rs_strict) - slippage)
        if day_sig:
            n_signal_days += 1
        if (i + 1) % 100 == 0:
            print(f"[tx] 进度 {i+1}/{last_i}  启动日={n_signal_days} "
                  f"strictA={len(buckets['strict']['A'])} strictB={len(buckets['strict']['B'])}",
                  file=sys.stderr)

    def pack(bk: dict) -> dict:
        return {
            "groups": [_stat("A_追涨停", bk["A"]), _stat("B_低吸放量", bk["B"]),
                       _stat("C_板块等权基准", bk["C"])],
            "welch_t_A_vs_B": round(_ttest2(bk["A"], bk["B"]), 2),
        }

    def wr(bk: dict, key: str) -> float:
        xs = bk[key]
        return round(100 * sum(1 for x in xs if x > 0) / len(xs), 1) if xs else 0.0

    out = {
        "window": {"start": start, "end": end, "hold_days": hold_days,
                   "min_limit_per_theme": min_limit,
                   "themes_effective": len(th_members),
                   "signal_days": n_signal_days,
                   # tushare daily.amount 单位为千元：50000 千元 = 5000 万元
                   "min_amount_wan": round(min_amount / 10, 1),   # 千元 → 万元
                   "slippage_pct": slippage},
        "ideal": pack(buckets["ideal"]),
        "exec": pack(buckets["exec"]),
        "strict": pack(buckets["strict"]),
        "cons": pack(buckets["cons"]),
        "rejects": {
            "A_total": rejects["A_total"], "B_total": rejects["B_total"],
            "A_one_word": rejects["A_one_word"], "B_one_word": rejects["B_one_word"],
            "sell_one_word_exec": rejects["sell_one_word_exec"],
            "sell_extended": rejects["sell_extended"],
            "extend_avg_days": round(rejects["extend_days_sum"] / rejects["sell_extended"], 2)
            if rejects["sell_extended"] else 0.0,
            "illiquid": rejects["illiquid"],
            "A_drop_rate": round(100 * rejects["A_one_word"] / rejects["A_total"], 2)
            if rejects["A_total"] else 0.0,
            "B_drop_rate": round(100 * rejects["B_one_word"] / rejects["B_total"], 2)
            if rejects["B_total"] else 0.0,
        },
        "by_regime_strict": {
            k: {"A": _stat("A", v["A"]), "B": _stat("B", v["B"]),
                "welch_t": round(_ttest2(v["A"], v["B"]), 2)}
            for k, v in sorted(by_regime_strict.items())
        },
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
    ap.add_argument("--min-amount", type=float, default=MIN_AMOUNT)
    ap.add_argument("--slippage", type=float, default=SLIPPAGE_PCT)
    args = ap.parse_args()

    r = run(args.start, args.end, args.hold, args.min_limit, args.themes,
            args.cap, args.min_amount, args.slippage)
    p = RESULT_DIR / f"ab_tx_{args.start}_{args.end}.json"
    p.write_text(json.dumps(r, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(r, ensure_ascii=False, indent=2))
    print(f"\n[backtest] → {p}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
