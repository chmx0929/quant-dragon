# -*- coding: utf-8 -*-
"""补齐 MA(3~10)×VOL(1.0/1.5) 缺失组合（此前误用 MA7 结果填充），再出完整网格。"""
from __future__ import annotations
import json, subprocess, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
sys.path.insert(0, r"E:/quant-dragon")
from config import v7 as V
ROOT = Path(r"E:/quant-dragon")
CACHE = "data/backtest/cache/marketx_20220104_20261204.pkl"
MAS = [3,4,5,6,7,8,9,10]
VOLS = [1.0,1.2,1.5]
VMAP = {1.0:"vol10",1.5:"vol15"}

def out_file(ma, vol):
    return ROOT/"reports"/f"_g2_{ma}_{str(vol).replace('.','p')}.json"

def existing(ma, vol):
    if vol == 1.2:
        p = ROOT/"reports"/f"_ma_ma{ma}.json"
        return p if p.exists() else None
    if ma == 7:
        p = ROOT/"reports"/f"_ma_ma7_{VMAP[vol]}.json"
        return p if p.exists() else None
    p = out_file(ma, vol)
    return p if p.exists() else None

def run(item):
    ma, vol = item
    out = str(out_file(ma, vol).relative_to(ROOT)).replace(chr(92), "/")
    cmd = V.as_command(cache=CACHE, out=out, end="20261204").split()
    i = cmd.index("--out")
    cmd = cmd[:i] + ["--breakout-ma", str(ma), "--vol-b", str(vol)] + cmd[i:]
    subprocess.run(" ".join(cmd), shell=True, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return ma, vol, out_file(ma, vol).exists()

todo = [(ma,vol) for ma in MAS for vol in VOLS if existing(ma,vol) is None]
print("待跑", len(todo), "组:", todo, flush=True)
with ThreadPoolExecutor(max_workers=3) as ex:
    for ma, vol, ok in ex.map(run, todo):
        print("done", ma, vol, ok, flush=True)

grid = {}
for ma in MAS:
    for vol in VOLS:
        p = existing(ma, vol) or out_file(ma, vol)
        if p.exists():
            d = json.loads(p.read_text(encoding="utf-8").replace("NaN", "null"))
            grid[f"{ma}|{vol}"] = {"n": d["n"], "cum": round(d["cum"],2), "win": round(d["win"],1), "mdd": round(d["mdd"],2)}
(ROOT/"reports/grid_ma_vol_20261206.json").write_text(json.dumps(grid, ensure_ascii=False, indent=1), encoding="utf-8")
lines = []
for title, key, fmt in (("笔数", "n", "{}"), ("毛累计%", "cum", "{:+.1f}"), ("胜率%", "win", "{:.1f}")):
    lines.append(f"### {title}")
    lines.append("| MA | 量能1.0 | 量能1.2 | 量能1.5 |")
    lines.append("|---|---|---|---|")
    for ma in MAS:
        cells = []
        for vol in VOLS:
            d = grid.get(f"{ma}|{vol}")
            cells.append(fmt.format(d[key]) if d else "—")
        lines.append(f"| MA{ma} | " + " | ".join(cells) + " |")
    lines.append("")
(ROOT/"reports/grid_ma_vol_20261206.md").write_text(chr(10).join(lines), encoding="utf-8")
print(chr(10).join(lines))
