# -*- coding: utf-8 -*-
"""PIT 敏感性 + 净额精确化基准。"""
from __future__ import annotations
import json, subprocess, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
sys.path.insert(0, r"E:/quant-dragon")
from config import v7 as V
ROOT = Path(r"E:/quant-dragon")
CACHE = "data/backtest/cache/marketx_20220104_20261204.pkl"
CASES = [
    ("base_netexact", []),
    ("concept_shuffle_7", ["--concept-shuffle", "7"]),
    ("concept_shuffle_13", ["--concept-shuffle", "13"]),
    ("sector_shuffle_7", ["--sector-shuffle", "7"]),
]

def run(item):
    tag, extra = item
    out = f"reports/_pit_{tag}.json"
    cmd = V.as_command(cache=CACHE, out=out, end="20261204").split()
    i = cmd.index("--out")
    cmd = cmd[:i] + extra + cmd[i:]
    r = subprocess.run(" ".join(cmd), shell=True, capture_output=True, text=True, encoding="utf-8", errors="replace")
    p = ROOT / out
    if not p.exists():
        return tag, {"error": (r.stderr or "")[-300:]}
    d = json.loads(p.read_text(encoding="utf-8").replace("NaN", "null"))
    return tag, {"n": d["n"], "cum": round(d["cum"], 2), "net": d.get("net_cum"),
                 "mdd": round(d["mdd"], 2), "win": round(d["win"], 1)}

rows = []
with ThreadPoolExecutor(max_workers=2) as ex:
    for tag, res in ex.map(run, CASES):
        rows.append({"tag": tag, **res})
        print(tag, res, flush=True)
(ROOT / "reports/pit_sensitivity_20261206.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
print("[done]")
