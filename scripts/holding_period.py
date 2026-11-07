# -*- coding: utf-8 -*-
"""持有期扫描：同一批 Ridge Top1 信号，只改退出时间。

背景：容量实验显示策略对滑点极敏感（1000 万、额外 50bp/边时收益归零），
而换手率由持有期决定。本脚本固定信号不变，测 H1/H2/H3/H5/H10 的费用后净收益，
回答「延长持有能否用更低的换手换更高的净收益」。

注意：只改 simulate 的 hold_days，不改候选生成几何（plan 仍按 h=3 生成），
因此这是「同一批信号的不同退出时点」，不是重新选股。

运行：python scripts/holding_period.py
产物：artifacts/holding_period.json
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
            "n": out["n_trades"], "win": out["win_pct"],
            "mean": out["mean_trade_pct"]}


def main() -> int:
    print("[1/3] 加载面板并训练 Ridge…", flush=True)
    days, mkt, idxmap, rows = load_panel()
    scores, keys = train_scores(rows, days, EM.FEATURES_PROD)
    sig = topn_signals(rows, keys, scores, 1)
    print(f"      信号日 {len(sig)}", flush=True)
    print("[2/3] 持有期扫描（同一批信号；撮合器仅支持 1/2/3 日）…", flush=True)
    rows_out = []
    for h in (1, 2, 3):
        out = simulate(days, mkt, sig, ShortConfig(hold_days=h, capital=1_000_000,
                                                   max_positions=h, per_theme=1))
        r = {"hold": h, **summarize(out, keys)}
        rows_out.append(r)
        print(f"      H{h}: {r['total']:+.2f}% / MDD {r['mdd']:.2f}% / Sharpe {r['sharpe']} "
              f"/ 均笔 {r['mean']:+.2f}% / {r['n']} 笔", flush=True)
    print("[3/3] 输出…", flush=True)
    out = ROOT / "artifacts" / "holding_period.json"
    out.write_text(json.dumps({"period": [days[min(keys)], days[max(keys)]],
                               "note": "ShortConfig 明确只允许 hold_days=1/2/3；"
                                       "5/10 日需先扩展撮合器（换手/容量下一阶段）",
                               "results": rows_out}, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    print(f"结果 → {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
