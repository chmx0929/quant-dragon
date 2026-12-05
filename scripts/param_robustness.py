# -*- coding: utf-8 -*-
"""参数扰动稳健性重跑（新口径 tail30_local=1）。10 组单参数 ±1 步 + 6 组联合。

输出 reports/v7_robust_new.json / .md
"""
from __future__ import annotations
import json, subprocess, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, r"E:/quant-dragon")
from config import v7 as V

ROOT = Path(r"E:/quant-dragon")
CACHE = "data/backtest/cache/marketx_20220104_20261204.pkl"
END = "20261204"
GROUPS = [
    ("base", []),
    ("p_tail30_0.9", ["--tail30-max", "0.9"]),
    ("p_tail30_1.1", ["--tail30-max", "1.1"]),
    ("p_vol_1.3", ["--vol-b", "1.3"]),
    ("p_vol_1.1", ["--vol-b", "1.1"]),
    ("p_pct_5", ["--pct-b", "5"]),
    ("p_pct_7", ["--pct-b", "7"]),
    ("p_sec_ret_2", ["--min-sec-ret5", "2"]),
    ("p_sec_ret_4", ["--min-sec-ret5", "4"]),
    ("p_sent_30", ["--sent-min", "30"]),
    ("p_sent_40", ["--sent-min", "40"]),
    ("j_tail_vol", ["--tail30-max", "0.9", "--vol-b", "1.3"]),
    ("j_tail_pct", ["--tail30-max", "1.1", "--pct-b", "5"]),
    ("j_vol_sec", ["--vol-b", "1.1", "--min-sec-ret5", "2"]),
    ("j_pct_sec", ["--pct-b", "7", "--min-sec-ret5", "4"]),
    ("j_sent_tail", ["--sent-min", "30", "--tail30-max", "0.9"]),
]
def run(item):
    tag, extra = item
    out = f"research/rebuild/rob_{tag}.json"
    cmd = V.as_command(cache=CACHE, out=out, end=END).split()
    i = cmd.index("--out")
    cmd = cmd[:i] + extra + cmd[i:]
    r = subprocess.run(" ".join(cmd), shell=True, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    p = ROOT / out
    if not p.exists():
        return tag, {"error": (r.stderr or "")[-200:]}
    d = json.loads(p.read_text(encoding="utf-8").replace("NaN", "null"))
    return tag, {"n": d["n"], "cum": round(d["cum"], 2), "mdd": round(d["mdd"], 2), "win": round(d["win"], 1)}
def main() -> int:
    rows = []
    with ThreadPoolExecutor(max_workers=2) as ex:
        for tag, res in ex.map(run, GROUPS):
            rows.append({"tag": tag, **res})
            print(tag, res, flush=True)
    rows = [r for r in rows if "cum" in r]
    base = next((r for r in rows if r["tag"] == "base"), None)
    cums = sorted(r["cum"] for r in rows)
    pct = lambda x: cums[int((len(cums)-1)*x)]
    base_rank = sorted([r["cum"] for r in rows]).index(base["cum"]) / (len(rows)-1) * 100 if base else None
    out = ROOT / "reports" / "v7_robust_new.json"
    out.write_text(json.dumps({"rows": rows, "median": pct(0.5), "p05": pct(0.05), "p95": pct(0.95),
                               "base_rank_pct": round(base_rank, 1) if base_rank is not None else None},
                              ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[done] median={pct(0.5)} p05={pct(0.05)} p95={pct(0.95)} base_rank={base_rank:.0f}%")
    return 0
if __name__ == "__main__":
    raise SystemExit(main())
