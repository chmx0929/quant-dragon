# -*- coding: utf-8 -*-
"""市场成交额门槛扫描：--market-amt-min-yi 0/10000/12000/15000/16000/17000/18000/20000 亿。

口径：现行基准（D10：77 笔/+860.63%/22.62%），其余全部相同；串行避免内存互拖。
"""
from __future__ import annotations
import json, subprocess, sys
from pathlib import Path
sys.path.insert(0, r"E:/quant-dragon")
from config import v7 as V
ROOT = Path(r"E:/quant-dragon")
CACHE = "data/backtest/cache/marketx_20220104_20261204.pkl"
END = "20261204"
VALS = [0, 10000, 12000, 15000, 16000, 17000, 18000, 20000]
rows = []
for v in VALS:
    out = f"reports/_mktamt_{v}.json"
    cmd = V.as_command(cache=CACHE, out=out, end=END).split()
    i = cmd.index("--market-amt-min-yi")
    cmd[i + 1] = str(v)
    r = subprocess.run(" ".join(cmd), shell=True, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    p = ROOT / out
    if not p.exists():
        print("FAIL", v, (r.stderr or "")[-200:], flush=True); continue
    d = json.loads(p.read_text(encoding="utf-8").replace("NaN", "null"))
    rets = sorted((t["ret"] for t in d["trades"]), reverse=True)
    def cum(rr):
        m = 1.0
        for x in rr: m *= 1 + x / 100.0
        return round((m - 1) * 100, 1)
    rows.append({"threshold_yi": v, "n": d["n"], "cum": round(d["cum"], 2), "mdd": round(d["mdd"], 2),
                 "win": round(d["win"], 1), "tail3": cum(rets[3:]),
                 "by_year": {k: round((x.get("ret_pct") or 0), 1) for k, x in (d.get("by_year") or {}).items()}})
    print(f"{v:>6} 亿: n={d['n']} cum={d['cum']:.1f}% mdd={d['mdd']:.2f}% win={d['win']:.1f}% tail3={cum(rets[3:])}%", flush=True)
(ROOT / "reports/mkt_amt_sweep_20261205.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
print("[done]")
