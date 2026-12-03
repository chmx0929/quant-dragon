# -*- coding: utf-8 -*-
"""组合层优化实验：每日 N 只等权 + 指数高波动闸门。

问题来源
--------
当前生产是「每日 1 只、持有 3 日、−8% 止损」。回测显示单票策略对池定义极度敏感，
且最大回撤 21.5%。本脚本只改**组合层**（每天买几只、什么日子不买），不改选股模型，
用来回答：分散到 2/3/5 只是否能在不牺牲收益的情况下降低回撤。

口径与 `excess_model` / `backtest_report` 完全一致：
复权标签、三折 walk-forward、purge 3 日、真实撮合、排除震荡市、同题材最多 1 只。

运行：python scripts/portfolio_opt.py
产物：artifacts/portfolio_opt.json
"""
from __future__ import annotations

import json
import math
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from quant.backtest.short_horizon import ShortConfig, simulate
from scripts.backtest_report import load_panel, train_scores
import scripts.excess_model as EM


def topn_signals(rows, keys, scores, n, skip_range=True, vol_gate=None):
    """每日按 Ridge 分数取前 N，同一题材最多 1 只（与生产「每题材 1 只」一致）。"""
    sig = {}
    for k in keys:
        rr = rows[k]
        if not rr:
            continue
        if skip_range and not rr[0]["regime_up"] and not rr[0]["regime_down"]:
            continue
        if vol_gate is not None and not vol_gate(k):
            continue
        order = sorted(range(len(rr)), key=lambda i: (-scores[k][i], rr[i]["code"]))
        seen, picks = set(), []
        for i in order:
            th = rr[i]["theme"]
            if th in seen:
                continue
            seen.add(th)
            picks.append(rr[i])
            if len(picks) >= n:
                break
        sig[k] = [{"code": p["code"], "theme": p["theme"],
                   "signal_date": p["signal_date"], "amount_yuan": p["amount_yuan"]}
                  for p in picks]
    return sig


def metrics(out, keys, days):
    curve = out["equity_curve"]
    lo, hi = min(keys), max(keys)
    seg = curve[lo:hi + 1]
    rets = [seg[i] / seg[i - 1] - 1 for i in range(1, len(seg)) if seg[i - 1] > 0]
    n = len(rets)
    ann = (seg[-1] / seg[0]) ** (252 / n) - 1 if n and seg[0] > 0 else None
    vol = statistics.stdev(rets) * math.sqrt(252) if n > 1 else None
    sharpe = (statistics.fmean(rets) * 252 - 0.02) / vol if vol else None
    return {
        "n": out["n_trades"], "total": round(out["return_pct"], 2),
        "mdd": round(out["max_drawdown_pct"], 2),
        "win": out["win_pct"], "mean": out["mean_trade_pct"],
        "ann": round(ann * 100, 2) if ann is not None else None,
        "vol": round(vol * 100, 2) if vol is not None else None,
        "sharpe": round(sharpe, 2) if sharpe else None,
        "calmar": round(ann * 100 / out["max_drawdown_pct"], 2)
                  if ann is not None and out["max_drawdown_pct"] else None,
        "unresolved": out.get("unresolved_positions"),
    }


def vol_gate_factory(days, idxmap, window=20, q=0.80):
    """扩展窗口分位：只用 T 及以前的数据算阈值，避免前视。"""
    closes = [float(idxmap[d]["close"]) if d in idxmap else None for d in days]
    rets = [None]
    for i in range(1, len(closes)):
        if closes[i] and closes[i - 1]:
            rets.append(closes[i] / closes[i - 1] - 1)
        else:
            rets.append(None)
    vols = [None] * len(days)
    for i in range(window, len(days)):
        w = [r for r in rets[i - window + 1:i + 1] if r is not None]
        if len(w) >= window // 2:
            vols[i] = statistics.stdev(w) * math.sqrt(252)
    cache = {}

    def gate(k):
        if k < window + 60 or vols[k] is None:
            return True
        if k not in cache:
            hist = [v for v in vols[:k] if v is not None]
            cache[k] = statistics.quantiles(hist, n=100)[int(q * 100) - 1] if len(hist) >= 60 else None
        thr = cache[k]
        return thr is None or vols[k] <= thr

    return gate


def main() -> int:
    print("[1/3] 加载面板并训练 Ridge…", flush=True)
    days, mkt, idxmap, rows = load_panel()
    scores, keys = train_scores(rows, days, EM.FEATURES_PROD)
    print(f"      测试日 {len(keys)} / 候选 {sum(len(v) for v in rows.values())}", flush=True)
    gate = vol_gate_factory(days, idxmap)
    results = []
    print("[2/3] 组合层实验…", flush=True)
    for n in (1, 2, 3, 5):
        sig = topn_signals(rows, keys, scores, n)
        cfg = ShortConfig(hold_days=3, capital=1_000_000, max_positions=3 * n, per_theme=1)
        out = simulate(days, mkt, sig, cfg)
        results.append({"name": f"每日 {n} 只", **metrics(out, keys, days),
                        "avg_per_day": round(sum(len(v) for v in sig.values()) / len(sig), 2)})
        print(f"      top{n}: {results[-1]['total']:+.2f}% / MDD {results[-1]['mdd']:.2f}% "
              f"/ Sharpe {results[-1]['sharpe']}", flush=True)
    for n in (1, 3):
        sig = topn_signals(rows, keys, scores, n, vol_gate=gate)
        cfg = ShortConfig(hold_days=3, capital=1_000_000, max_positions=3 * n, per_theme=1)
        out = simulate(days, mkt, sig, cfg)
        results.append({"name": f"每日 {n} 只 + 高波动日不买", **metrics(out, keys, days),
                        "avg_per_day": round(sum(len(v) for v in sig.values()) / len(sig), 2)})
        print(f"      top{n}+volgate: {results[-1]['total']:+.2f}% / MDD {results[-1]['mdd']:.2f}% "
              f"/ Sharpe {results[-1]['sharpe']}", flush=True)
    print("[3/3] 输出…", flush=True)
    out = ROOT / "artifacts" / "portfolio_opt.json"
    out.write_text(json.dumps({"period": [days[min(keys)], days[max(keys)]],
                               "results": results}, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    print(f"\n{'方案':24s}{'笔数':>6s}{'累计':>9s}{'回撤':>8s}{'年化':>8s}{'Sharpe':>8s}{'Calmar':>8s}")
    for r in results:
        print(f"{r['name']:24s}{r['n']:>6d}{r['total']:>+8.1f}%{r['mdd']:>+7.1f}%"
              f"{(r['ann'] or 0):>+7.1f}%{(r['sharpe'] or 0):>8.2f}{(r['calmar'] or 0):>8.2f}")
    print(f"结果 → {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
