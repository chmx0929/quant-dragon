#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Event test: buy top first-limit-probability names next open, hold1.

Train <=2025, test 2026 only. Actual open limit-up is unfillable. Top1/Top3.
"""
from __future__ import annotations

import json
import statistics
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from lightgbm import LGBMClassifier  # noqa: E402
from quant.backtest.short_horizon import ShortConfig, limit_price, simulate, valid_bar  # noqa: E402
from scripts.export_quantbox_first_limit import FEATURES, build, num, tushare_market  # noqa: E402
import pickle  # noqa: E402
from scripts.export_quantbox_first_limit import CACHE  # noqa: E402

OUT = ROOT / "artifacts" / "first_limit_event_report.json"


def signals(df, mkt, days, n):
    idx = {d: i for i, d in enumerate(days)}; sig = {}
    for d, g in df.groupby("date"):
        gs = g.sort_values("prob", ascending=False).head(n)
        i = idx.get(d)
        if i is None: continue
        out = []
        for _, x in gs.iterrows():
            q = mkt[days[i+1]].get(x["code"])
            if not q or not valid_bar(q): continue
            if num(q.get("open")) >= limit_price(num(q.get("pre_close")), True) - 1e-8: continue
            out.append({"code": x["code"], "theme": x["code"], "signal_date": d, "amount_yuan": float(x["amount_yi"]) * 1e8})
        if out: sig[i] = out
    return sig


def run(df, mkt, days, n):
    sig = signals(df, mkt, days, n)
    if not sig: return {"ok": False}
    res = simulate(days, mkt, sig, ShortConfig(hold_days=1, capital=1_000_000, max_positions=n,
                                                per_theme=10, capacity=.01, stop_pct=0, exit_mode="open",
                                                same_day_reentry=True), start=min(sig), end=len(days))
    curve = res["equity_curve"]; trades = res["trades"]
    total = curve[-1]/curve[0]-1 if curve else 0
    m = len(curve); ann = (1+total)**(252/m)-1 if m and total>-1 else None
    mdd = min([v/max(curve[:i+1])-1 for i,v in enumerate(curve)] or [0])
    return {"ok": True, "total_pct": round(total*100,2), "ann_pct": round(ann*100,2) if ann is not None else None,
            "mdd_pct": round(mdd*100,2), "n_trades": len(trades),
            "win_pct": round(100*sum(1 for t in trades if t["ret"]>0)/len(trades),2) if trades else None,
            "mean_trade_pct": round(100*statistics.fmean(t["ret"] for t in trades),3) if trades else None}


def main() -> int:
    mkt, days, latest, pro = tushare_market()
    meta = pickle.loads((CACHE / "pit_stock_meta.pkl").read_bytes())["stocks"]
    df, _ = build(mkt, days, meta, latest)
    train = df[df["date"] <= "20251231"]
    valid = df[df["date"] >= "20260101"].copy()
    model = LGBMClassifier(n_estimators=300, learning_rate=.03, num_leaves=31, min_child_samples=100,
                           subsample=.8, colsample_bytree=.8, class_weight="balanced", random_state=42, n_jobs=4, verbosity=-1)
    model.fit(train[FEATURES], train["label"])
    valid["prob"] = model.predict_proba(valid[FEATURES])[:,1]
    out = {"generated_at": datetime.now().isoformat(timespec="seconds"), "date": latest,
           "train_rows": len(train), "valid_rows": len(valid),
           "base_rate_pct": round(100*float(valid["label"].mean()),3),
           "top1": run(valid, mkt, days, 1), "top3": run(valid, mkt, days, 3)}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
