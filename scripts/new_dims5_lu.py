# -*- coding: utf-8 -*-
"""涨停家数门：36/44/46 邻域。"""
import json, subprocess, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
sys.path.insert(0, r"E:/quant-dragon")
from config import v7 as V
ROOT = Path(r"E:/quant-dragon")
CACHE = "data/backtest/cache/marketx_20220104_20261204.pkl"
def run(v):
    out = f"reports/_nd5_lu{v}.json"
    cmd = V.as_command(cache=CACHE, out=out, end="20261204").split()
    i = cmd.index("--out")
    cmd = cmd[:i] + ["--min-limit-up", str(v)] + cmd[i:]
    r = subprocess.run(" ".join(cmd), shell=True, capture_output=True, text=True, encoding="utf-8", errors="replace")
    p = ROOT / out
    if not p.exists():
        return v, {"error": (r.stderr or "")[-150:]}
    d = json.loads(p.read_text(encoding="utf-8").replace("NaN", "null"))
    return v, {"n": d["n"], "cum": round(d["cum"], 2), "net": d.get("net_cum"), "mdd": round(d["mdd"], 2),
               "win": round(d["win"], 1),
               "by_year": {k: round(x.get("ret_pct") or 0, 1) for k, x in (d.get("by_year") or {}).items()}}
rows = []
with ThreadPoolExecutor(max_workers=2) as ex:
    for v, res in ex.map(run, [36, 44, 46]):
        rows.append({"v": v, **res}); print(v, res, flush=True)
(ROOT / "reports/new_dims5_lu_20261206.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
print("[done]")
