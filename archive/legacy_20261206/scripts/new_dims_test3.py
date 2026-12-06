# -*- coding: utf-8 -*-
"""涨停梯队门平台 + PIT 敏感性扩样。"""
from __future__ import annotations
import json, subprocess, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
sys.path.insert(0, r"E:/quant-dragon")
from config import v7 as V
ROOT = Path(r"E:/quant-dragon")
CACHE = "data/backtest/cache/marketx_20220104_20261204.pkl"
CASES = [
    ("limitup20", ["--min-limit-up", "20"]),
    ("limitup30", ["--min-limit-up", "30"]),
    ("limitup50", ["--min-limit-up", "50"]),
    ("limitup40_again", ["--min-limit-up", "40"]),
    ("sector_shuf3", ["--sector-shuffle", "3"]),
    ("sector_shuf7b", ["--sector-shuffle", "7"]),
    ("concept_shuf3", ["--concept-shuffle", "3"]),
    ("concept_shuf5", ["--concept-shuffle", "5"]),
]

def run(item):
    tag, extra = item
    out = f"reports/_nd3_{tag}.json"
    cmd = V.as_command(cache=CACHE, out=out, end="20261204").split()
    i = cmd.index("--out")
    cmd = cmd[:i] + extra + cmd[i:]
    r = subprocess.run(" ".join(cmd), shell=True, capture_output=True, text=True, encoding="utf-8", errors="replace")
    p = ROOT / out
    if not p.exists():
        return tag, {"error": (r.stderr or "")[-250:]}
    d = json.loads(p.read_text(encoding="utf-8").replace("NaN", "null"))
    rets = sorted((t["ret"] for t in d["trades"]), reverse=True)
    def cum(rr):
        m = 1.0
        for x in rr: m *= 1 + x / 100.0
        return round((m - 1) * 100, 1)
    return tag, {"n": d["n"], "cum": round(d["cum"], 2), "net": d.get("net_cum"), "mdd": round(d["mdd"], 2),
                 "win": round(d["win"], 1), "tail10": cum(rets[10:]),
                 "by_year": {k: round((x.get("ret_pct") or 0), 1) for k, x in (d.get("by_year") or {}).items()}}

rows = []
with ThreadPoolExecutor(max_workers=2) as ex:
    for tag, res in ex.map(run, CASES):
        rows.append({"tag": tag, **res})
        print(tag, res, flush=True)
(ROOT / "reports/new_dims3_20261206.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
print("[done]")
