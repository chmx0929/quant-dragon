# -*- coding: utf-8 -*-
"""安慰剂扩样：--rank random 种子 11~25（WorkBuddy 已跑 1~10），对比策略 112/+886.63%。"""
from __future__ import annotations
import json, subprocess, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
sys.path.insert(0, r"E:/quant-dragon")
from config import v7 as V
ROOT = Path(r"E:/quant-dragon")
CACHE = "data/backtest/cache/marketx_20220104_20261204.pkl"

def run(seed):
    out = f"reports/_placebo_s{seed}.json"
    cmd = V.as_command(cache=CACHE, out=out, end="20261204", legacy=True).split()
    i = cmd.index("--out")
    cmd = cmd[:i] + ["--rank", "random", "--seed", str(seed)] + cmd[i:]
    r = subprocess.run(" ".join(cmd), shell=True, capture_output=True, text=True, encoding="utf-8", errors="replace")
    p = ROOT / out
    if not p.exists():
        return seed, {"error": (r.stderr or "")[-160:]}
    d = json.loads(p.read_text(encoding="utf-8").replace("NaN", "null"))
    return seed, {"n": d["n"], "cum": round(d["cum"], 2), "net": d.get("net_cum"), "mdd": round(d["mdd"], 2), "win": round(d["win"], 1)}

rows = []
seeds = list(range(11, 31))
with ThreadPoolExecutor(max_workers=2) as ex:
    for seed, res in ex.map(run, seeds):
        rows.append({"seed": seed, **res})
        print(seed, res, flush=True)
(ROOT / "reports/placebo_seeds_20261206.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
cums = sorted(r["cum"] for r in rows if "cum" in r)
print("[done] n=", len(cums), "min", cums[0] if cums else None, "median", cums[len(cums)//2] if cums else None, "max", cums[-1] if cums else None)
