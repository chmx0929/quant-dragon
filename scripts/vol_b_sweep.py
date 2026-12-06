# -*- coding: utf-8 -*-
"""VOL_B 1.1~1.8 全扫（MA7 固定，现行其余条件；已有 1.0/1.2/1.5/2.0 结果复用）。"""
from __future__ import annotations
import json, subprocess, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
sys.path.insert(0, r"E:/quant-dragon")
from config import v7 as V
ROOT = Path(r"E:/quant-dragon")
CACHE = "data/backtest/cache/marketx_20220104_20261204.pkl"
VOLS = [1.1,1.2,1.3,1.4,1.5,1.6,1.7,1.8]
KNOWN = {1.0:"_ma_ma7_vol10.json",1.2:"_ma_ma7.json",1.5:"_ma_ma7_vol15.json",2.0:"_ma_ma7_vol20.json"}

def out_file(v):
    return ROOT/"reports"/f"_vb_{str(v).replace('.','p')}.json"

def existing(v):
    if v in KNOWN:
        p = ROOT/"reports"/KNOWN[v]
        return p if p.exists() else None
    p = out_file(v)
    return p if p.exists() else None

def run(v):
    out = str(out_file(v).relative_to(ROOT)).replace(chr(92), "/")
    cmd = V.as_command(cache=CACHE, out=out, end="20261204").split()
    i = cmd.index("--out")
    cmd = cmd[:i] + ["--vol-b", str(v)] + cmd[i:]
    subprocess.run(" ".join(cmd), shell=True, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return v, out_file(v).exists()

todo = [v for v in VOLS if existing(v) is None]
print("待跑", todo, flush=True)
with ThreadPoolExecutor(max_workers=3) as ex:
    for v, ok in ex.map(run, todo):
        print("done", v, ok, flush=True)

rows = []
for v in VOLS:
    p = existing(v) or out_file(v)
    if not p.exists():
        continue
    d = json.loads(p.read_text(encoding="utf-8").replace("NaN", "null"))
    rets = sorted((t["ret"] for t in d["trades"]), reverse=True)
    def cum(rr):
        m = 1.0
        for x in rr: m *= 1 + x/100.0
        return round((m-1)*100,1)
    rows.append({"vol": v, "n": d["n"], "cum": round(d["cum"],2), "net": d.get("net_cum"),
                 "mdd": round(d["mdd"],2), "win": round(d["win"],1), "tail10": cum(rets[10:])})
(ROOT/"reports/vol_b_sweep_20261206.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
print("| VOL_B | 笔数 | 毛累计 | 净累计 | 回撤 | 胜率 | 剔最赚10笔 |")
print("|---|---:|---:|---:|---:|---:|---:|")
for r in rows:
    print(f"| {r['vol']} | {r['n']} | {r['cum']:+.2f}% | {r['net']:+.2f}% | {r['mdd']:.2f}% | {r['win']:.1f}% | {r['tail10']:+.1f}% |")
