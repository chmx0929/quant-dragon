# -*- coding: utf-8 -*-
"""预测超额阈值闸门：只在模型有正期望时出手。

现状是「每天必买 1 只」，包括模型预测为负的日子（例如 2026-11-06 推的标的
预测超额 −0.26%）。本脚本测试：当 Ridge 预测超额低于阈值时空仓，
能否在不牺牲收益的情况下降低回撤与交易成本。

口径与生产一致（复权标签/三折/purge3/真实撮合/排除震荡/每题材 1 只）。
运行：python scripts/score_gate.py
产物：artifacts/score_gate.json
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
from scripts.portfolio_opt import topn_signals
import scripts.excess_model as EM


def gated_signals(rows, keys, scores, thr):
    """每日 Top1；若预测超额 < thr 则当天不买。"""
    sig = {}
    for k in keys:
        rr = rows[k]
        if not rr[0]["regime_up"] and not rr[0]["regime_down"]:
            continue
        order = sorted(range(len(rr)), key=lambda i: (-scores[k][i], rr[i]["code"]))
        i = order[0]
        if scores[k][i] < thr:
            continue
        p = rr[i]
        sig[k] = [{"code": p["code"], "theme": p["theme"],
                   "signal_date": p["signal_date"], "amount_yuan": p["amount_yuan"]}]
    return sig


def summarize(out, keys):
    curve = out["equity_curve"]
    lo, hi = min(keys), max(keys)
    seg = curve[lo:hi + 1]
    rets = [seg[i] / seg[i - 1] - 1 for i in range(1, len(seg)) if seg[i - 1] > 0]
    n = len(rets)
    ann = (seg[-1] / seg[0]) ** (252 / n) - 1 if n and seg[0] > 0 else 0
    vol = statistics.stdev(rets) * math.sqrt(252) if n > 1 else 0
    return {"total": round(out["return_pct"], 2), "mdd": round(out["max_drawdown_pct"], 2),
            "ann": round(ann * 100, 2),
            "sharpe": round((statistics.fmean(rets) * 252 - 0.02) / vol, 2) if vol else None,
            "calmar": round(ann * 100 / out["max_drawdown_pct"], 2) if out["max_drawdown_pct"] else None,
            "n": out["n_trades"], "win": out["win_pct"]}


def main() -> int:
    print("[1/3] 加载面板并训练 Ridge…", flush=True)
    days, mkt, idxmap, rows = load_panel()
    scores, keys = train_scores(rows, days, EM.FEATURES_PROD)
    print(f"      测试日 {len(keys)}", flush=True)
    print("[2/3] 阈值扫描（0 = 只在预测超额为正时买）…", flush=True)
    rows_out = []
    for thr in (-1.0, 0.0, 0.005, 0.01, 0.02):
        sig = gated_signals(rows, keys, scores, thr)
        out = simulate(days, mkt, sig, ShortConfig(hold_days=3, capital=1_000_000,
                                                   max_positions=3, per_theme=1))
        r = {"thr_pct": round(thr * 100, 2) if thr > -1 else "不限（现状）",
             "signal_days": len(sig), **summarize(out, keys)}
        rows_out.append(r)
        print(f"      thr={r['thr_pct']}: {r['total']:+.2f}% / MDD {r['mdd']:.2f}% "
              f"/ Sharpe {r['sharpe']} / {r['n']} 笔 / 信号日 {r['signal_days']}", flush=True)
    print("[3/3] 输出…", flush=True)
    out = ROOT / "artifacts" / "score_gate.json"
    out.write_text(json.dumps({"period": [days[min(keys)], days[max(keys)]],
                               "results": rows_out}, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    print(f"结果 → {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
