# -*- coding: utf-8 -*-
"""市场成交额门槛：低档位扫描（2000~6000 亿）+ 各年上证成交额分布。"""
import json, pickle, subprocess, sys
from pathlib import Path
import numpy as np
sys.path.insert(0, r"E:/quant-dragon")
from config import v7 as V
ROOT = Path(r"E:/quant-dragon")
CACHE = "data/backtest/cache/marketx_20220104_20261204.pkl"
# 上证成交额分布（亿元）
mkt = pickle.loads(sorted((ROOT / "data/backtest/cache").glob("marketx_20220104_*.pkl"))[-1].read_bytes())
days = sorted(mkt)
import scripts.backtest_plan_portfolio as B
pro = B.TX._pro()
idf = pro.index_daily(ts_code="000001.SH", start_date=days[0], end_date=days[-1]).sort_values("trade_date")
amt = {str(r["trade_date"]): float(r["amount"]) / 1e5 for _, r in idf.iterrows()}
for y in ("2022", "2023", "2024", "2025", "2026"):
    v = np.array([amt[d] for d in days if d[:4] == y and d in amt])
    print(f"{y}: 上证成交额 中位 {np.median(v):.0f} 亿 | p10 {np.percentile(v,10):.0f} | p90 {np.percentile(v,90):.0f} | n={len(v)}")
rows = []
for v in (2000, 3000, 4000, 5000):
    out = f"reports/_mktamt_{v}.json"
    cmd = V.as_command(cache=CACHE, out=out, end="20261204").split()
    i = cmd.index("--market-amt-min-yi")
    cmd[i + 1] = str(v)
    r = subprocess.run(" ".join(cmd), shell=True, capture_output=True, text=True, encoding="utf-8", errors="replace")
    p = ROOT / out
    if not p.exists():
        print("FAIL", v, (r.stderr or "")[-150:], flush=True); continue
    d = json.loads(p.read_text(encoding="utf-8").replace("NaN", "null"))
    rows.append({"threshold_yi": v, "n": d["n"], "cum": round(d["cum"], 2), "mdd": round(d["mdd"], 2),
                 "win": round(d["win"], 1),
                 "by_year": {k: round((x.get("ret_pct") or 0), 1) for k, x in (d.get("by_year") or {}).items()}})
    print(f"{v} 亿: n={d['n']} cum={d['cum']:.1f}% mdd={d['mdd']:.2f}% win={d['win']:.1f}%", flush=True)
(ROOT / "reports/mkt_amt_sweep_low_20261205.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
