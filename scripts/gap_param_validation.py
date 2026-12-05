# -*- coding: utf-8 -*-
"""补齐：D7 后尚未验证的参数（买点阈值 / 过滤 / 执行）在当前基准 77/+860.63% 上跑单因素 A/B。

覆盖：PCT_B、VOL_B、MIN_AMT、MAX_MV_YI、SENT_LAG、ENTRY_MA28、BREAKOUT_MODE、MIN_LIST_DAYS。
输出：reports/_gap_<tag>.json + reports/gap_validation_20261205.json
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
    ("base2", []),
    ("pctb5", ["--pct-b", "5"]),
    ("pctb7", ["--pct-b", "7"]),
    ("volb11", ["--vol-b", "1.1"]),
    ("volb13", ["--vol-b", "1.3"]),
    ("minamt3e7", ["--min-amt", "30000000"]),
    ("minamt1e8", ["--min-amt", "100000000"]),
    ("maxmv500", ["--max-mv", "500"]),
    ("maxmv1500", ["--max-mv", "1500"]),
    ("sentlag0", ["--sent-lag", "0"]),
    ("sentlag2", ["--sent-lag", "2"]),
    ("noma28", ["--entry-ma28", "0"]),
    ("brkhigh20", ["--breakout-mode", "high20"]),
    ("brkhigh60", ["--breakout-mode", "high60"]),
    ("minlist30", ["--min-list-days", "30"]),
]

def run(item):
    tag, extra = item
    out = f"reports/_gap_{tag}.json"
    cmd = V.as_command(cache=CACHE, out=out, end="20261204").split()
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
        for x in rr:
            m *= 1 + x / 100.0
        return round((m - 1) * 100, 1)
    return tag, {"n": d["n"], "cum": round(d["cum"], 2), "mdd": round(d["mdd"], 2),
                 "win": round(d["win"], 1), "tail3": cum(rets[3:]),
                 "by_year": {k: round((x.get("ret_pct") or 0), 1) for k, x in (d.get("by_year") or {}).items()}}

rows = []
with ThreadPoolExecutor(max_workers=2) as ex:
    for tag, res in ex.map(run, CASES):
        rows.append({"tag": tag, **res})
        print(tag, res, flush=True)
(ROOT / "reports/gap_validation_20261205.json").write_text(
    json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
print("[done]")
