# -*- coding: utf-8 -*-
"""突破均线窗口 MA3~MA10 与量能阈值实验。基于当前配置生成命令，行情截至 2026-12-04。"""
from __future__ import annotations
import json, subprocess, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
sys.path.insert(0, r"E:/quant-dragon")
from config import v7 as V
ROOT = Path(r"E:/quant-dragon")
CACHE = "data/backtest/cache/marketx_20220104_20261204.pkl"
CASES = [("ma3", ["--breakout-ma", "3"]), ("ma4", ["--breakout-ma", "4"]),
         ("ma5", ["--breakout-ma", "5"]), ("ma6", ["--breakout-ma", "6"]),
         ("ma7", []), ("ma8", ["--breakout-ma", "8"]),
         ("ma9", ["--breakout-ma", "9"]), ("ma10", ["--breakout-ma", "10"]),
         ("ma7_vol0", ["--vol-b", "0.0"]), ("ma7_vol10", ["--vol-b", "1.0"]),
         ("ma7_vol15", ["--vol-b", "1.5"]), ("ma7_vol20", ["--vol-b", "2.0"])]

def run(item):
    tag, extra = item
    out = f"reports/_ma_{tag}.json"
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
                 "win": round(d["win"], 1), "tail10": cum(rets[10:]),
                 "by_year": {k: round((x.get("ret_pct") or 0), 1) for k, x in (d.get("by_year") or {}).items()}}
rows = []
with ThreadPoolExecutor(max_workers=2) as ex:
    for tag, res in ex.map(run, CASES):
        rows.append({"tag": tag, **res})
        print(tag, res, flush=True)
(ROOT / "reports/breakout_ma_sweep_20261206.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
print("[done]")
