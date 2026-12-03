# -*- coding: utf-8 -*-
"""冲高回调 vs 超跌反弹：同一行情、同一费用、同一仓位的对照回测。

为什么另写一套
--------------
线上主策略是「题材 + 趋势 + 回踩买区」，超跌反弹是反向信号，直接改
`levels.compute_levels` 会把两种逻辑混在一起，无法判断差异来自信号还是几何。
本脚本用**同一份全 A 日线**、同一费用、同一持仓上限，只替换「T 日收盘选谁」：

- 冲高回调（趋势回踩）：
    close > MA20 > MA60，20 日涨幅 > 10%，距 20 日高点回撤 1.5%~8%，
    20 日均额 > 5,000 万，5 日均额 < 20 日均额 × 1.1；按 20 日涨幅取第 1。
- 超跌反弹：
    RSI14 < 30，close < MA20 × 0.90，20 日跌幅 > 15%，
    距 20 日低点 < 5%，20 日均额 > 5,000 万；按 RSI 升序取第 1。

执行
----
- T 日收盘出信号，T+1 开盘买；开盘一字涨停不买，一字跌停不卖；
- 最多 3 只并发，每日最多 1 只，等权；
- 费用用 `config.fees`（佣金/印花税/过户费/滑点），整手；
- 冲高回调：持有 3 个交易日后开盘卖（与线上短打一致）；
- 超跌反弹：TP/STOP/最长 20 日，另测「收盘站上 MA10 即离场」的反弹目标版。

输出：artifacts/strategy_oversold_compare.json
"""
from __future__ import annotations

import argparse
import json
import math
import pickle
import statistics
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from config import fees
from config.settings import MAIN_BOARD_PREFIX

CACHE = ROOT / "data" / "backtest" / "cache"
MARKET = CACHE / "marketx_20220104_20261111.pkl"
MIN_AMT20 = 5_000.0       # 千元 ⇒ 5000 万元
MAX_POS = 3


def _arr(vals, dtype=float):
    return np.asarray(vals, dtype=dtype)


def indicators(mkt, days, code):
    """返回单只股票的复权价格与指标数组；数据不足返回 None。"""
    n = len(days)
    raw = [mkt[d].get(code) for d in days]
    close = np.full(n, np.nan)
    open_ = np.full(n, np.nan)
    high = np.full(n, np.nan)
    low = np.full(n, np.nan)
    pre = np.full(n, np.nan)
    amt = np.full(n, np.nan)
    for i, r in enumerate(raw):
        if not r:
            continue
        try:
            o, h, l, c, pc = (float(r[k]) for k in ("open", "high", "low", "close", "pre_close"))
            if not (o > 0 and h > 0 and l > 0 and c > 0 and pc > 0 and l <= min(o, c) <= max(o, c) <= h):
                continue
            open_[i], high[i], low[i], close[i], pre[i] = o, h, l, c, pc
            amt[i] = float(r.get("amount") or np.nan)
        except (KeyError, TypeError, ValueError):
            continue

    # 复权价格链：p_t = p_{t-1} × close/pre_close，避免除权缺口制造假信号
    p = np.full(n, np.nan)
    last = np.nan
    for i in range(n):
        if not np.isfinite(close[i]):
            continue
        last = close[i] if not np.isfinite(last) else last * close[i] / pre[i]
        p[i] = last
    adj = p / close

    def roll_mean(x, w):
        out = np.full(n, np.nan)
        for i in range(w - 1, n):
            seg = x[i - w + 1:i + 1]
            if np.isfinite(seg).all():
                out[i] = seg.mean()
        return out

    ma10, ma20, ma60 = roll_mean(p, 10), roll_mean(p, 20), roll_mean(p, 60)
    ret20 = np.full(n, np.nan)
    ret20[20:] = p[20:] / p[:-20] - 1
    hi20 = np.full(n, np.nan)
    lo20 = np.full(n, np.nan)
    for i in range(19, n):
        seg = p[i - 19:i + 1]
        if np.isfinite(seg).all():
            hi20[i], lo20[i] = seg.max(), seg.min()
    a5, a20 = roll_mean(amt, 5), roll_mean(amt, 20)

    # RSI14（简单均值版，和项目 price.rsi 口径一致）
    rsi = np.full(n, np.nan)
    for i in range(14, n):
        seg = p[i - 14:i + 1]
        if not np.isfinite(seg).all():
            continue
        diff = np.diff(seg)
        up = diff[diff > 0].sum() / 14
        dn = -diff[diff < 0].sum() / 14
        rsi[i] = 100.0 if dn == 0 else 100 - 100 / (1 + up / dn)

    return {
        "open": open_, "high": high, "low": low, "close": close, "pre": pre,
        "p": p, "adj": adj, "ma10": ma10, "ma20": ma20, "ma60": ma60,
        "ret20": ret20, "hi20": hi20, "lo20": lo20, "a5": a5, "a20": a20, "rsi": rsi,
    }


def build_signals(days, ind):
    """返回 (冲高回调信号, 超跌反弹信号)，结构 {t: [(code, score), ...]}。"""
    pull, over = {}, {}
    for code, d in ind.items():
        if d is None:
            continue
        for t in range(60, len(days) - 1):
            if not np.isfinite(d["close"][t]) or not np.isfinite(d["a20"][t]):
                continue
            if d["a20"][t] < MIN_AMT20:
                continue
            c, ma20, ma60 = d["close"][t], d["ma20"][t], d["ma60"][t]
            if not (np.isfinite(ma20) and np.isfinite(ma60)):
                continue
            # 冲高回调
            if (c > ma20 > ma60 and d["ret20"][t] > 0.10
                    and np.isfinite(d["hi20"][t]) and np.isfinite(d["a5"][t])):
                dd = c / d["hi20"][t] - 1
                if -0.08 <= dd <= -0.015 and d["a5"][t] < d["a20"][t] * 1.1:
                    pull.setdefault(t, []).append((code, float(d["ret20"][t])))
            # 超跌反弹
            if (np.isfinite(d["rsi"][t]) and d["rsi"][t] < 30
                    and c < ma20 * 0.90 and d["ret20"][t] < -0.15
                    and np.isfinite(d["lo20"][t]) and c / d["lo20"][t] - 1 < 0.05):
                over.setdefault(t, []).append((code, float(d["rsi"][t])))
    for sig, reverse in ((pull, True), (over, False)):
        for t in sig:
            sig[t].sort(key=lambda x: x[1], reverse=reverse)
            del sig[t][3:]
    return pull, over


def _limit_up(row):
    return row["open"] >= row["pre_close"] * 1.095


def _limit_down_locked(row):
    return row["open"] <= row["pre_close"] * 0.905 and abs(row["high"] - row["low"]) < 1e-9


def simulate(days, mkt, signals, *, hold_days=None, tp=0.0, stop=0.0,
             max_hold=20, exit_ma10=False, indicators_by_code=None):
    """通用事件回测：T 日信号 → T+1 开盘买，按 hold/tp/stop/MA10 退出。"""
    cash = 1_000_000.0
    pos = {}          # code -> dict(shares, cost, entry_idx, entry_px)
    trades, equity = [], []
    for i, day in enumerate(days):
        q = mkt.get(day) or {}
        # ---- 离场 ----
        for code, st in list(pos.items()):
            row = q.get(code)
            if not row:
                continue
            if i <= st["entry_idx"]:
                continue
            if _limit_down_locked(row):
                continue
            px, why = None, ""
            if hold_days:
                if i >= st["entry_idx"] + hold_days:
                    px, why = row["open"], "timeout_open"
            else:
                if stop and row["open"] <= st["entry_px"] * (1 - stop):
                    px, why = row["open"], "stop_gap"
                elif tp and row["open"] >= st["entry_px"] * (1 + tp):
                    px, why = row["open"], "tp_gap"
                elif stop and row["low"] <= st["entry_px"] * (1 - stop):
                    px, why = st["entry_px"] * (1 - stop), "stop"
                elif tp and row["high"] >= st["entry_px"] * (1 + tp):
                    px, why = st["entry_px"] * (1 + tp), "tp"
                elif exit_ma10 and i > st["entry_idx"]:
                    d = indicators_by_code.get(code)
                    if d is not None and np.isfinite(d["ma10"][i]) and row["close"] > d["ma10"][i]:
                        px, why = row["close"], "ma10"
                elif i >= st["entry_idx"] + max_hold:
                    px, why = row["close"], "timeout_close"
            if px and px > 0:
                gross = st["shares"] * px
                cash += fees.sell_cash(gross, code)
                cost = st["cost"]
                trades.append({"code": code, "ret": fees.sell_cash(gross, code) / cost - 1,
                               "hold": i - st["entry_idx"], "reason": why})
                del pos[code]
        # ---- 入场：用前一日信号 ----
        sig = signals.get(i - 1, []) if i > 0 else []
        slots = MAX_POS - len(pos)
        for code, _score in sig[:slots]:
            if code in pos:
                continue
            row = q.get(code)
            if not row or _limit_up(row):
                continue
            px = float(row["open"])
            equity_now = cash + sum(
                p["shares"] * (q.get(c, {}).get("close") or p["entry_px"])
                for c, p in pos.items())
            budget = min(cash, equity_now / MAX_POS)
            shares = int(budget / (px * (1 + 0.0003)) / 100) * 100
            if shares < 100:
                continue
            gross = shares * px
            need = fees.buy_cash(gross, code)
            if need > cash:
                shares -= 100
                if shares < 100:
                    continue
                gross = shares * px
                need = fees.buy_cash(gross, code)
                if need > cash:
                    continue
            cash -= need
            pos[code] = {"shares": shares, "cost": need, "entry_idx": i, "entry_px": px}
        equity.append(cash + sum(
            p["shares"] * (q.get(c, {}).get("close") or p["entry_px"])
            for c, p in pos.items()))
    nav = np.asarray(equity, dtype=float)
    ret = nav[-1] / 1_000_000.0 - 1 if len(nav) else 0
    peak, mdd = -1e9, 0.0
    for v in nav:
        peak = max(peak, v)
        mdd = min(mdd, v / peak - 1)
    n = len(nav)
    ann = (1 + ret) ** (252 / n) - 1 if n else 0
    rets = np.diff(nav) / nav[:-1] if n > 1 else np.array([])
    vol = float(np.std(rets, ddof=1) * math.sqrt(252)) if len(rets) > 1 else 0
    return {"total": round(ret * 100, 2), "ann": round(ann * 100, 2),
            "vol": round(vol * 100, 2),
            "sharpe": round((ann - 0.02) / vol, 2) if vol else None,
            "mdd": round(mdd * 100, 2), "trades": len(trades),
            "win": round(100 * sum(t["ret"] > 0 for t in trades) / len(trades), 2) if trades else None,
            "mean": round(100 * statistics.fmean(t["ret"] for t in trades), 3) if trades else None,
            "hold": round(statistics.fmean(t["hold"] for t in trades), 1) if trades else None}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default=None, help="默认最早缓存")
    ap.add_argument("--end", default=None, help="默认最近缓存末日")
    a = ap.parse_args()
    mkt = pickle.loads(MARKET.read_bytes())
    days = sorted(mkt)
    if a.start:
        days = [d for d in days if d >= a.start]
    if a.end:
        days = [d for d in days if d <= a.end]
    codes = sorted(c for c in set().union(*(set(v) for v in mkt.values()))
                   if c.split(".")[0][:3] in MAIN_BOARD_PREFIX)
    print(f"[cmp] {len(days)} 日 × {len(codes)} 只主板", flush=True)
    ind = {c: indicators(mkt, days, c) for c in codes}
    pull, over = build_signals(days, ind)
    print(f"[cmp] 信号：冲高回调 {sum(map(len,pull.values()))} 条 / "
          f"超跌反弹 {sum(map(len,over.values()))} 条", flush=True)

    rows = [
        ("冲高回调·持3日", simulate(days, mkt, pull, hold_days=3)),
        ("超跌反弹·TP6/STOP8/H20", simulate(days, mkt, over, tp=0.06, stop=0.08,
                                          max_hold=20, indicators_by_code=ind)),
        ("超跌反弹·TP10/STOP8/H20", simulate(days, mkt, over, tp=0.10, stop=0.08,
                                           max_hold=20, indicators_by_code=ind)),
        ("超跌反弹·站上MA10离场", simulate(days, mkt, over, tp=0.10, stop=0.08,
                                        max_hold=20, exit_ma10=True, indicators_by_code=ind)),
    ]
    print(f"\n{'策略':26s}{'累计':>9s}{'年化':>9s}{'波动':>8s}{'Sharpe':>8s}"
          f"{'回撤':>8s}{'笔数':>6s}{'胜率':>7s}{'均笔':>8s}{'持有':>6s}")
    for name, r in rows:
        print(f"{name:26s}{r['total']:>+8.2f}%{r['ann']:>+8.2f}%{r['vol']:>7.2f}%"
              f"{(r['sharpe'] or 0):>8.2f}{r['mdd']:>+7.2f}%{r['trades']:>6d}"
              f"{(r['win'] or 0):>6.1f}%{(r['mean'] or 0):>+7.3f}%{(r['hold'] or 0):>5.1f}")
    out = ROOT / "artifacts" / "strategy_oversold_compare.json"
    out.write_text(json.dumps({"days": [days[0], days[-1]], "codes": len(codes),
                               "signals": {"pullback": sum(map(len, pull.values())),
                                           "oversold": sum(map(len, over.values()))},
                               "results": [{"name": n, **r} for n, r in rows]},
                              ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"结果 → {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
