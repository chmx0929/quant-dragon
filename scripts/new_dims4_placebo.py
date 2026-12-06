# -*- coding: utf-8 -*-
"""涨停家数门 38/42 邻域 + 安慰剂扩样（种子 11~20）。"""
from __future__ import annotations
import json, subprocess, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
sys.path.insert(0, r"E:/quant-dragon")
from config import v7 as V
ROOT = Path(r"E:/quant-dragon")
CACHE = "data/backtest/cache/marketx_20220104_20261204.pkl"

def run(item):
    tag, extra = item
    out = f"reports/_nd4_{tag}.json"
    cmd = V.as_command(cache=CACHE, out=out, end="20261204").split()
    i = cmd.index("--out")
    cmd = cmd[:i] + extra + cmd[i:]
    r = subprocess.run(" ".join(cmd), shell=True, capture_output=True, text=True, encoding="utf-8", errors="replace")
    p = ROOT / out
    if not p.exists():
        return tag, {"error": (r.stderr or "")[-200:]}
    d = json.loads(p.read_text(encoding="utf-8").replace("NaN", "null"))
    rets = sorted((t["ret"] for t in d["trades"]), reverse=True)
    def cum(rr):
        m = 1.0
        for x in rr: m *= 1 + x / 100.0
        return round((m - 1) * 100, 1)
    return tag, {"n": d["n"], "cum": round(d["cum"], 2), "net": d.get("net_cum"), "mdd": round(d["mdd"], 2),
                 "win": round(d["win"], 1), "tail10": cum(rets[10:])}

CASES = [("limitup38", ["--min-limit-up", "38"]), ("limitup42", ["--min-limit-up", "42"])]
CASES += [(f"placebo_s{s}", ["--rank", "random", "--seed", str(s)]) for s in range(11, 21)]
rows = []
with ThreadPoolExecutor(max_workers=2) as ex:
    for tag, res in ex.map(run, CASES):
        rows.append({"tag": tag, **res})
        print(tag, res, flush=True)
(ROOT / "reports/new_dims4_placebo_20261206.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
pl = [r["cum"] for r in rows if r["tag"].startswith("placebo") and "cum" in r]
pl.sort()
print("[done] placebo n=", len(pl), "min", pl[0] if pl else None, "median", pl[len(pl)//2] if pl else None, "max", pl[-1] if pl else None)
