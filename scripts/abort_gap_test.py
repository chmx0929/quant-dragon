# -*- coding: utf-8 -*-
"""G1：abort-open-gap 参数化验收 + 邻域 A/B。"""
import json, subprocess, sys
from pathlib import Path
sys.path.insert(0, r"E:/quant-dragon")
from config import v7 as V
ROOT = Path(r"E:/quant-dragon")
CACHE = "data/backtest/cache/marketx_20220104_20261204.pkl"
rows = []
for v in (None, 5.0, 7.0, 12.0, 15.0):
    tag = "default" if v is None else str(v).replace(".", "p")
    out = f"reports/_gap_abort_{tag}.json"
    cmd = V.as_command(cache=CACHE, out=out, end="20261204").split()
    i = cmd.index("--out")
    cmd = cmd[:i] + ([] if v is None else ["--abort-open-gap", str(v)]) + cmd[i:]
    r = subprocess.run(" ".join(cmd), shell=True, capture_output=True, text=True, encoding="utf-8", errors="replace")
    p = ROOT / out
    if not p.exists():
        print("FAIL", v, (r.stderr or "")[-200:], flush=True); continue
    d = json.loads(p.read_text(encoding="utf-8").replace("NaN", "null"))
    rows.append({"value": v if v is not None else 9.5, "tag": tag, "n": d["n"], "cum": round(d["cum"], 2),
                 "mdd": round(d["mdd"], 2), "win": round(d["win"], 1),
                 "by_year": {k: round((x.get("ret_pct") or 0), 1) for k, x in (d.get("by_year") or {}).items()}})
    print(f"abort={v if v is not None else 9.5}: n={d['n']} cum={d['cum']:.1f}% mdd={d['mdd']:.2f}% win={d['win']:.1f}%", flush=True)
(ROOT / "reports/abort_gap_20261205.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
print("[done]")
