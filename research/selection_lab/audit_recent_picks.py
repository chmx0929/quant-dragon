#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Recent selection audit only: picks -> T+3 open-to-open outcomes.

No stop loss, no position sizing. This is a small-sample diagnostic, not a
model validation.
"""
from __future__ import annotations

import json
import math
import pickle
import statistics
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LIVE = ROOT / "data" / "live"
CACHE = ROOT / "data" / "backtest" / "cache"
OUT = Path(__file__).resolve().parent
MAIN = ("600", "601", "603", "605", "000", "001", "002", "003")


def main():
    mkt = pickle.loads((CACHE / "marketx_20220104_20261127.pkl").read_bytes())
    dates = sorted(mkt)
    di = {d: i for i, d in enumerate(dates)}
    picks = {}
    for p in sorted(LIVE.glob("pick_2026*.json")):
        if "intent" in p.name:
            continue
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        as_of = str(d.get("as_of") or "")
        gen = str(d.get("generated_at") or "")
        for r in (d.get("result") or {}).get("buy_recommendations") or []:
            code = str(r.get("ts_code") or "")
            if not code:
                continue
            key = (as_of, code)
            if key not in picks or gen > picks[key].get("_gen", ""):
                rr = dict(r); rr["_gen"] = gen; rr["_as_of"] = as_of
                picks[key] = rr
    rows = []
    for (as_of, code), r in picks.items():
        i = di.get(as_of)
        if i is None or i + 4 >= len(dates):
            continue
        entry_d, exit_d = dates[i + 1], dates[i + 4]
        q0 = (mkt.get(entry_d) or {}).get(code)
        q1 = (mkt.get(exit_d) or {}).get(code)
        if not q0 or not q1:
            continue
        op = float(q0.get("open") or 0); ex = float(q1.get("open") or 0)
        if op <= 0 or ex <= 0:
            continue
        ret = ex / op - 1
        if abs(ret) > 0.6:
            continue
        # equal-weight main-board benchmark on same entry/exit
        b = []
        for c, m0 in (mkt.get(entry_d) or {}).items():
            if str(c)[:3] not in MAIN: continue
            m1 = (mkt.get(exit_d) or {}).get(c)
            if not m1: continue
            try:
                e = float(m0.get("open") or 0); x = float(m1.get("open") or 0)
            except (TypeError, ValueError):
                continue
            if e > 0 and x > 0:
                rr = x / e - 1
                if abs(rr) < 0.6: b.append(rr)
        bench = statistics.fmean(b) if b else 0.0
        feats = {"candidate_score": r.get("candidate_score"), "sel_rank": r.get("sel_rank"),
                 "pct_chg": (r.get("cand_metrics") or {}).get("pct_chg"),
                 "vol_ratio": r.get("vol_ratio"), "dist_ma20": (r.get("cand_metrics") or {}).get("dist_ma20_pct"),
                 "mom20": (r.get("cand_metrics") or {}).get("mom20"),
                 "amount_yi": (r.get("cand_metrics") or {}).get("amount_yi"),
                 "turnover": (r.get("cand_metrics") or {}).get("turnover"),
                 "risk_pct": (r.get("metrics") or {}).get("risk_pct"),
                 "news_strong": r.get("news_strong"), "atr_pct": r.get("atr_pct")}
        rows.append({"as_of": as_of, "entry": entry_d, "exit": exit_d, "code": code,
                     "name": r.get("name"), "theme": r.get("theme"), "stage": r.get("theme_stage"),
                     "route": r.get("route"), "ret": ret, "bench": bench, "excess": ret - bench,
                     **feats})
    if not rows:
        print("no rows"); return 2
    def summ(v):
        v = [float(x) for x in v if x is not None and math.isfinite(float(x))]
        return {"n": len(v), "mean_pct": round(statistics.fmean(v)*100, 2) if v else None,
                "hit_pct": round(sum(1 for x in v if x > 0)/len(v)*100, 1) if v else None,
                "median_pct": round(statistics.median(v)*100, 2) if v else None}
    out = {"n": len(rows), "period": [min(r["as_of"] for r in rows), max(r["as_of"] for r in rows)],
           "overall": summ([r["excess"] for r in rows]),
           "raw_ret": summ([r["ret"] for r in rows]),
           "by_stage": {}, "by_rank": {}, "by_route": {},
           "corr": {}, "notes": "T+3 open-to-open; one per (as_of,code); small sample; no stops/position sizing"}
    for key in ("stage", "route"):
        g = defaultdict(list)
        for r in rows: g[r[key]].append(r["excess"])
        out["by_"+key] = {str(k): summ(v) for k, v in sorted(g.items(), key=lambda kv: -len(kv[1]))}
    for key in ("sel_rank",):
        g = defaultdict(list)
        for r in rows: g[r[key]].append(r["excess"])
        out["by_"+key] = {str(k): summ(v) for k, v in sorted(g.items(), key=lambda kv: str(kv[0]))}
    for f in ("candidate_score", "pct_chg", "vol_ratio", "dist_ma20", "mom20", "amount_yi", "turnover", "risk_pct", "news_strong", "atr_pct"):
        pairs = [(float(r[f]), r["excess"]) for r in rows if r[f] is not None]
        if len(pairs) >= 10:
            xs = [p[0] for p in pairs]; ys = [p[1] for p in pairs]
            mx = statistics.fmean(xs); my = statistics.fmean(ys)
            cov = sum((x-mx)*(y-my) for x, y in pairs)
            sx = math.sqrt(sum((x-mx)**2 for x in xs)); sy = math.sqrt(sum((y-my)**2 for y in ys))
            out["corr"][f] = round(cov/(sx*sy), 3) if sx and sy else None
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "recent_selection_audit.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    raise SystemExit(main())
