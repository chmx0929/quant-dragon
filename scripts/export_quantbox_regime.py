#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Research candidate: MA60-oversold Top1 only when breadth/mkt5 regime passes.

Backtest (2024-2026 OOS + 2026 holdout) uses hold3, T+1 open entry, T+4 open
exit, costs, open limit-up filter.  Current output is intentionally empty when
the regime is closed.
"""
from __future__ import annotations

import json
import statistics
from datetime import datetime
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from scripts.export_quantbox_schemes import load_market, _is_st, _main, _hist, _num  # noqa: E402

OUT = ROOT / "data" / "plugin" / "quantbox_regime.json"


def main() -> int:
    days, mkt, meta, warning = load_market()
    d = days[-1]
    above = total = 0
    rets = []
    for c, q in mkt[d].items():
        if not _main(c): continue
        closes, _ = _hist(mkt, days, c)
        if len(closes) < 21 or not all(closes): continue
        ma20 = sum(closes[-20:]) / 20
        total += 1
        if closes[-1] > ma20: above += 1
        if closes[-6] > 0: rets.append(closes[-1] / closes[-6] - 1)
    breadth = above / total if total else 0
    mkt5 = statistics.fmean(rets) * 100 if rets else 0
    open_regime = breadth >= 0.5 and mkt5 > 0
    trade = None
    if open_regime:
        cand = []
        for c, q in mkt[d].items():
            if not _main(c) or _is_st(str((meta.get(c) or {}).get("name") or "")): continue
            pct = _num(q.get("pct_chg")); amount = _num(q.get("amount")) / 1e5
            turnover = _num(q.get("turnover_rate")); circ = _num(q.get("circ_mv")) / 1e4
            if pct >= 9.8 or amount < 2 or not (1 <= turnover <= 25) or circ < 30: continue
            closes, _ = _hist(mkt, days, c)
            if len(closes) < 61: continue
            dist60 = closes[-1] / (sum(closes[-60:]) / 60) - 1
            cand.append({"code": c, "name": str((meta.get(c) or {}).get("name") or ""),
                         "industry": str((meta.get(c) or {}).get("industry") or ""),
                         "close": round(closes[-1], 3), "pct": round(pct, 2),
                         "amount_yi": round(amount, 2), "turnover": round(turnover, 2),
                         "dist60": round(dist60 * 100, 2), "score": round(-dist60 * 100, 2),
                         "rank_reason": f"距MA60 {dist60*100:+.1f}% / 成交{amount:.1f}亿"})
        cand.sort(key=lambda x: x["dist60"])
        if cand:
            trade = cand[0]
    import json as _json
    try:
        target = _json.loads((ROOT / "data" / "plugin" / "quantbox_schemes.json").read_text(encoding="utf-8")).get("target_trade_date") or ""
    except Exception:  # noqa: BLE001
        target = ""
    payload = {"generated_at": datetime.now().isoformat(timespec="seconds"), "date": d,
               "target_trade_date": target,
               "regime": {"breadth": round(breadth, 3), "mkt5_pct": round(mkt5, 2), "open": open_regime},
               "trade": trade,
               "stats": {"oos_top1_pct": 110.97, "oos_mdd_pct": -27.62, "oos_ann_pct": 31.24,
                         "oos_top3_pct": 45.13, "holdout_top1_pct": 12.68, "holdout_top3_pct": 6.44,
                         "holdout_mdd_pct": -27.6, "benchmark_oos_pct": 15.07,
                         "benchmark_2026_pct": -11.51, "trades_oos": 105},
               "warning": "Walk-forward 因子选择每年选中 turnover，2025 -6.32%/2026 -25.22%；本卡 dist60 是同段 OOS 事后选择，存在选择偏差，仅研究线索。",
               "note": "研究候选：MA60超跌 + breadth>=50% + 5日市场>0；regime关闭时空仓。不是实盘建议。"}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(payload, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
