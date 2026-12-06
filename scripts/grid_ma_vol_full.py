# -*- coding: utf-8 -*-
"""MA3~10 × VOL 1.0~1.6 完整二维网格：补齐缺失格（28 个），复用已有结果。"""
from __future__ import annotations
import json, subprocess, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
sys.path.insert(0, r"E:/quant-dragon")
from config import v7 as V
ROOT = Path(r"E:/quant-dragon")
CACHE = "data/backtest/cache/marketx_20220104_20261204.pkl"
MAS = [3,4,5,6,7,8,9,10]
VOLS = [1.0,1.1,1.2,1.3,1.4,1.5,1.6]

def fname(ma, vol):
    s = "1p0" if vol == 1.0 else str(vol).replace(".", "p")
    return f"_g3_{ma}_{s}.json"

def existing(ma, vol):
    if vol == 1.2:
        p = ROOT/"reports"/f"_ma_ma{ma}.json"; return p if p.exists() else None
    if ma == 7:
        if vol in (1.1,1.3,1.4,1.6):
            p = ROOT/"reports"/f"_vb_{str(vol).replace('.','p')}.json"; return p if p.exists() else None
        if vol == 1.0:
            p = ROOT/"reports"/"_ma_ma7_vol10.json"; return p if p.exists() else None
        if vol == 1.5:
            p = ROOT/"reports"/"_ma_ma7_vol15.json"; return p if p.exists() else None
    p = ROOT/"reports"/f"_g2_{ma}_{str(vol).replace('.','p')}.json"
    if p.exists(): return p
    p = ROOT/"reports"/fname(ma, vol)
    return p if p.exists() else None

def run(item):
    ma, vol = item
    out = str((ROOT/"reports"/fname(ma, vol)).relative_to(ROOT)).replace(chr(92), "/")
    cmd = V.as_command(cache=CACHE, out=out, end="20261204").split()
    i = cmd.index("--out")
    cmd = cmd[:i] + ["--breakout-ma", str(ma), "--vol-b", str(vol)] + cmd[i:]
    subprocess.run(" ".join(cmd), shell=True, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return ma, vol, (ROOT/"reports"/fname(ma, vol)).exists()

todo = [(ma,vol) for ma in MAS for vol in VOLS if existing(ma,vol) is None]
print("待跑", len(todo), flush=True)
with ThreadPoolExecutor(max_workers=4) as ex:
    for ma, vol, ok in ex.map(run, todo):
        print("done", ma, vol, ok, flush=True)

grid = {}
for ma in MAS:
    for vol in VOLS:
        p = existing(ma, vol)
        if p and p.exists():
            d = json.loads(p.read_text(encoding="utf-8").replace("NaN", "null"))
            grid[f"{ma}|{vol}"] = {"n": d["n"], "cum": round(d["cum"],2), "win": round(d["win"],1), "mdd": round(d["mdd"],2), "net": d.get("net_cum")}
(ROOT/"reports/grid_ma_vol_full_20261206.json").write_text(json.dumps(grid, ensure_ascii=False, indent=1), encoding="utf-8")

def row_cells(ma, key, fmt):
    cells = []
    for vol in VOLS:
        d = grid.get(f"{ma}|{vol}")
        cells.append(fmt.format(d[key]) if d else "—")
    return " | ".join(cells)

lines = []
for title, key, fmt in (("笔数", "n", "{}"), ("毛累计%", "cum", "{:+.1f}"), ("胜率%", "win", "{:.1f}")):
    lines.append(f"### {title}")
    lines.append("| MA \\ 量能 | " + " | ".join(str(v) for v in VOLS) + " |")
    lines.append("|---" + "|---"*len(VOLS) + "|")
    for ma in MAS:
        lines.append(f"| MA{ma} | " + row_cells(ma, key, fmt) + " |")
    lines.append("")
(ROOT/"reports/grid_ma_vol_full_20261206.md").write_text(chr(10).join(lines), encoding="utf-8")
print(chr(10).join(lines))
