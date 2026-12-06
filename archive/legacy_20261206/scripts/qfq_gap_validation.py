# -*- coding: utf-8 -*-
"""QFQ 新基准（78/+796.92%/23.45%/53.8%）上的待验证清单批次。

卖出侧：EXIT_SEC_DROP_PCT 邻域、板块连弱窗口、MIN_MA_VALID
概念层：CONCEPT_POOL 档位、CONCEPT_MODE=0
买点变体：二次上车 SECOND_ENTRY_DAYS=10
结构性：固定止损 10/12/15
共 16 组，串行 2 并发。
"""
from __future__ import annotations
import json, subprocess, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
sys.path.insert(0, r"E:/quant-dragon")
from config import v7 as V
ROOT = Path(r"E:/quant-dragon")
CACHE = "data/backtest/cache/marketx_20220104_20261204.pkl"
CASES = [
    ("base_q", []),
    ("secdrop_1p5", ["--exit-sec-drop", "-1.5"]),
    ("secdrop_2", ["--exit-sec-drop", "-2.0"]),
    ("secdrop_3", ["--exit-sec-drop", "-3.0"]),
    ("secdrop_4", ["--exit-sec-drop", "-4.0"]),
    ("weakdays1", ["--sec-weak-days", "1"]),
    ("weakdays3", ["--sec-weak-days", "3"]),
    ("minma5", ["--min-ma-valid", "5"]),
    ("minma9", ["--min-ma-valid", "9"]),
    ("pool_ge30", ["--concept-pool", "ge30"]),
    ("pool_all", ["--concept-pool", "all"]),
    ("pool_top60", ["--concept-pool", "top60"]),
    ("concept_off", ["--concept-mode", "0"]),
    ("second_entry10", ["--second-entry-days", "10"]),
    ("stop10", ["--stop-loss", "10"]),
    ("stop12", ["--stop-loss", "12"]),
    ("stop15", ["--stop-loss", "15"]),
]

def run(item):
    tag, extra = item
    out = f"reports/_q_{tag}.json"
    cmd = V.as_command(cache=CACHE, out=out, end="20261204").split()
    i = cmd.index("--out")
    cmd = cmd[:i] + extra + cmd[i:]
    r = subprocess.run(" ".join(cmd), shell=True, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    p = ROOT / out
    if not p.exists():
        return tag, {"error": (r.stderr or "")[-200:]}
    d = json.loads(p.read_text(encoding="utf-8").replace("NaN", "null"))
    rets = sorted((t["ret"] for t in d["trades"]), reverse=True)
    def cum(rr):
        m = 1.0
        for x in rr: m *= 1 + x / 100.0
        return round((m - 1) * 100, 1)
    return tag, {"n": d["n"], "cum": round(d["cum"], 2), "mdd": round(d["mdd"], 2),
                 "win": round(d["win"], 1), "tail3": cum(rets[3:]),
                 "by_year": {k: round((x.get("ret_pct") or 0), 1) for k, x in (d.get("by_year") or {}).items()}}

rows = []
with ThreadPoolExecutor(max_workers=2) as ex:
    for tag, res in ex.map(run, CASES):
        rows.append({"tag": tag, **res})
        print(tag, res, flush=True)
(ROOT / "reports/qfq_validation_20261205.json").write_text(
    json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
print("[done]")
