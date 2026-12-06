# -*- coding: utf-8 -*-
"""盘中 10 分钟扫描 vs 收盘判定的卖出 overlay：step=10/20/30 × fill=bar/next。"""
import json, subprocess, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
ROOT = Path(r"E:/quant-dragon")
CASES = [
    (10, "bar"), (10, "next"),
    (20, "bar"), (20, "next"),
    (30, "bar"), (30, "next"),
]

def run(c):
    step, fill = c
    out = f"reports/_intr_s{step}_{fill}.json"
    cmd = f"E:/anaconda3/python.exe scripts/intraday_scan_backtest.py --step {step} --fill {fill} --out {out}"
    r = subprocess.run(cmd, shell=True, capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=ROOT)
    p = ROOT / out
    if not p.exists():
        return c, {"error": (r.stderr or "")[-200:]}
    d = json.loads(p.read_text(encoding="utf-8"))
    return c, {"n": d["n"], "cum": d["cum"], "mdd": d["mdd"], "changed": d["changed"],
               "improved": d["improved"], "worsened": d["worsened"], "hits": d["hit_count"]}

rows = []
with ThreadPoolExecutor(max_workers=2) as ex:
    for c, res in ex.map(run, CASES):
        rows.append({"step": c[0], "fill": c[1], **res})
        print(c, res, flush=True)
(ROOT / "reports/intraday_10min_20261206.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
print("[done]")
