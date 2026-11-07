# -*- coding: utf-8 -*-
"""容量与成本敏感性：这套策略能装多少钱、滑点翻倍后还剩多少。

为什么必须做
------------
与机构对比时，最容易犯的错是拿「100 万小资金回测收益」去比「数百亿产品净值」。
本脚本固定选股信号（Ridge Top1 + 排除震荡），只改变资金规模与额外滑点，
量化收益随容量的衰减曲线，给出可复制的容量边界。

运行：python scripts/capacity_study.py
产物：artifacts/capacity_study.json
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
            "ann": round(ann * 100, 2), "sharpe": round((statistics.fmean(rets) * 252 - 0.02) / vol, 2) if vol else None,
            "n": out["n_trades"], "win": out["win_pct"],
            "rejects": out.get("rejects") or {}}


def main() -> int:
    print("[1/3] 加载面板并训练 Ridge…", flush=True)
    days, mkt, idxmap, rows = load_panel()
    scores, keys = train_scores(rows, days, EM.FEATURES_PROD)
    sig = topn_signals(rows, keys, scores, 1)
    print(f"      信号日 {len(sig)}", flush=True)

    print("[2/3] 资金规模敏感性（1% ADV 容量约束不变）…", flush=True)
    sizes = [("100 万", 1_000_000), ("1000 万", 10_000_000),
             ("5000 万", 50_000_000), ("1 亿", 100_000_000), ("5 亿", 500_000_000)]
    cap_rows = []
    for label, cap in sizes:
        out = simulate(days, mkt, sig, ShortConfig(hold_days=3, capital=cap,
                                                   max_positions=3, per_theme=1))
        cap_rows.append({"capital": label, **summarize(out, keys)})
        r = cap_rows[-1]
        print(f"      {label:6s} {r['total']:>+8.2f}% / MDD {r['mdd']:.1f}% / 笔数 {r['n']} "
              f"/ 拒绝 {r['rejects']}", flush=True)

    print("[3/3] 额外滑点敏感性（1000 万）…", flush=True)
    slip_rows = []
    for bps in (0, 15, 35, 50):
        out = simulate(days, mkt, sig, ShortConfig(hold_days=3, capital=10_000_000,
                                                   max_positions=3, per_theme=1,
                                                   extra_slippage_bps=bps))
        slip_rows.append({"extra_bps": bps, **summarize(out, keys)})
        r = slip_rows[-1]
        print(f"      +{bps:2d}bp/边 {r['total']:>+8.2f}% / MDD {r['mdd']:.1f}% / Sharpe {r['sharpe']}",
              flush=True)
    out = ROOT / "artifacts" / "capacity_study.json"
    out.write_text(json.dumps({"period": [days[min(keys)], days[max(keys)]],
                               "capacity": cap_rows, "slippage": slip_rows},
                              ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"结果 → {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
