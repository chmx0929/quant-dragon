# -*- coding: utf-8 -*-
"""修复单位后：10/30 分钟盘中卖出 overlay + 缓冲变体。"""
import json, subprocess, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
ROOT = Path(r"E:/quant-dragon")
CASES = [
    (10, "bar", 0.0), (10, "bar", 1.0),
    (10, "next", 0.0), (30, "bar", 0.0),
]

def run(c):
    step, fill, buf = c
    out = f"reports/_intr2_s{step}_{fill}_b{buf}.json"
    cmd = (f"E:/anaconda3/python.exe scripts/intraday_scan_backtest.py --step {step} "
           f"--fill {fill} --buffer {buf} --out {out}")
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
        rows.append({"step": c[0], "fill": c[1], "buffer": c[2], **res})
        print(c, res, flush=True)
(ROOT / "reports/intraday_10min_fixed_20261206.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
print("[done]")
