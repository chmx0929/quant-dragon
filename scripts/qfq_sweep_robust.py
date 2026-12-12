# -*- coding: utf-8 -*-
"""QFQ 基准补齐：板块跌幅阈值邻域(4) + 参数扰动 16 组。串行 2 并发。"""
from __future__ import annotations
import json, subprocess, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
sys.path.insert(0, r"E:/quant-dragon")
from config import v7 as V
ROOT = Path(r"E:/quant-dragon")
CACHE = "data/backtest/cache/marketx_20220104_20261204.pkl"
CASES = [
    ("secdrop_1p5", ["--exit-sec-drop", "-1.5"]),
    ("secdrop_2", ["--exit-sec-drop", "-2.0"]),
    ("secdrop_3", ["--exit-sec-drop", "-3.0"]),
    ("secdrop_4", ["--exit-sec-drop", "-4.0"]),
    ("rob_tail30_0p9", ["--tail30-max", "0.9"]),
    ("rob_tail30_1p1", ["--tail30-max", "1.1"]),
    ("rob_volb_1p1", ["--vol-b", "1.1"]),
    ("rob_volb_1p3", ["--vol-b", "1.3"]),
    ("rob_pct_5", ["--pct-b", "5"]),
    ("rob_pct_7", ["--pct-b", "7"]),
    ("rob_sec_2", ["--min-sec-ret5", "2"]),
    ("rob_sec_4", ["--min-sec-ret5", "4"]),
    ("rob_sent_30", ["--sent-min", "30"]),
    ("rob_sent_40", ["--sent-min", "40"]),
    ("rob_turn_2p5", ["--turn-ratio-max", "2.5"]),
    ("rob_turn_3p5", ["--turn-ratio-max", "3.5"]),
    ("rob_senth_85", ["--sent-hold", "85"]),
    ("rob_senth_97", ["--sent-hold", "97"]),
    ("rob_dumpvol_1p2", ["--dump-vol-mult", "1.2"]),
    ("rob_dumpvol_2p0", ["--dump-vol-mult", "2.0"]),
]

def run(item):
    tag, extra = item
    out = f"reports/_q_{tag}.json"
    cmd = V.as_command(cache=CACHE, out=out, end="20261204", legacy=True).split()
    i = cmd.index("--out")
    cmd = cmd[:i] + extra + cmd[i:]
    r = subprocess.run(" ".join(cmd), shell=True, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    p = ROOT / out
    if not p.exists():
        return tag, {"error": (r.stderr or "")[-160:]}
    d = json.loads(p.read_text(encoding="utf-8").replace("NaN", "null"))
    rets = sorted((t["ret"] for t in d["trades"]), reverse=True)
    def cum(rr):
        m = 1.0
        for x in rr: m *= 1 + x / 100.0
        return round((m - 1) * 100, 1)
    return tag, {"n": d["n"], "cum": round(d["cum"], 2), "mdd": round(d["mdd"], 2),
                 "win": round(d["win"], 1), "tail3": cum(rets[3:])}

rows = []
with ThreadPoolExecutor(max_workers=2) as ex:
    for tag, res in ex.map(run, CASES):
        rows.append({"tag": tag, **res})
        print(tag, res, flush=True)
(ROOT / "reports/qfq_sweep_robust_20261205.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
print("[done]")
