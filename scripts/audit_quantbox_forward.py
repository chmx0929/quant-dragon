#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Post-close audit of archived pre-open recommendations.

For each archived scheme snapshot:
- entry = target-day open
- hit = any high in target..target+2 (3 trading days) > entry
- rank monotonicity = rank vs max-high return
This measures the claim; it cannot guarantee future prices.
"""
from __future__ import annotations

import json
import statistics
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import tushare as ts  # noqa: E402
from config.settings import tushare_token  # noqa: E402

HIST = ROOT / "data" / "plugin" / "history"
OUT = ROOT / "artifacts" / "quantbox_forward_audit.json"


def main() -> int:
    pro = ts.pro_api(tushare_token())
    snaps = sorted(HIST.glob("*/manifest.json")) if HIST.exists() else []
    if not snaps:
        print("no archived snapshots"); return 2
    out = {"snapshots": [], "note": "hit = target open -> any high in 3 trading days above entry; this is measurement, not guarantee"}
    for mf in snaps:
        d = json.loads(mf.read_text(encoding="utf-8"))
        target = str(d.get("target_trade_date") or "")
        if not target: continue
        # future target: skip
        if target > datetime.now().strftime("%Y%m%d"):
            out["snapshots"].append({"as_of": d.get("as_of"), "target": target, "skipped": "future"})
            continue
        scheme_path = mf.parent / "quantbox_schemes.json"
        if not scheme_path.exists(): continue
        s = json.loads(scheme_path.read_text(encoding="utf-8"))
        try:
            base = pro.daily(trade_date=target)
            cal = pro.trade_cal(exchange="SSE", is_open="1", start_date=target,
                                end_date=(datetime.now() + timedelta(days=400)).strftime("%Y%m%d"))
            fut = [x for x in sorted(cal["cal_date"].astype(str).tolist()) if x >= target][:3]
            highs = {}
            for dd in fut:
                q = pro.daily(trade_date=dd)
                highs[dd] = {str(r["ts_code"]): float(r["high"]) for _, r in q.iterrows()}
            opens = {str(r["ts_code"]): float(r["open"]) for _, r in base.iterrows()}
        except Exception as e:  # noqa: BLE001
            out["snapshots"].append({"as_of": d.get("as_of"), "target": target, "error": str(e)[:200]})
            continue
        result = {"as_of": d.get("as_of"), "target": target, "schemes": {}}
        for key, sch in (s.get("schemes") or {}).items():
            rows = []
            for rank, p in enumerate(sch.get("picks") or [], 1):
                c = p.get("code"); o = opens.get(c)
                if not o: continue
                hi = max((highs[dd].get(c, 0) for dd in fut), default=0)
                rows.append({"rank": rank, "code": c, "open": o, "max_high": hi,
                             "hit": bool(hi > o), "max_ret_pct": round((hi/o-1)*100, 2) if o else None})
            if not rows: continue
            result["schemes"][key] = {"n": len(rows), "hit_pct": round(100*sum(1 for r in rows if r["hit"])/len(rows), 2),
                                       "avg_max_ret_pct": round(statistics.fmean(r["max_ret_pct"] for r in rows), 2),
                                       "top1": rows[0], "rows": rows}
        out["snapshots"].append(result)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1)[:5000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
