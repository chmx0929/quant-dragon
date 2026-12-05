# -*- coding: utf-8 -*-
"""参数扰动稳健性重跑（新口径 tail30_local=1）。10 组单参数 ±1 步 + 6 组联合。

★ 2026-12-05（D10）：这份脚本产出的旧结果（`reports/v7_robust_new_20261205.md`）**整段作废** ——
  它跑在 D7 修板块单位之前的坏数据上。本次同步做了三处修正才允许重跑：

  1. **缓存改用 `marketx_live.pkl`** —— 旧脚本用 `marketx_20220104_20261204.pkl`，
     与现行基准（75 笔 / +659.87%）不是同一个文件 ⇒ 就算数字对得上也不能当同口径比较；
  2. **串行执行** —— 原本 `ThreadPoolExecutor(max_workers=2)`，两个回测各占 ~8.8 GB
     会互相拖到几乎零推进（本项目已知坑）；16 组并行更不可能；
  3. **产物改名为 `v7_robust_d10.json/.md`** —— 不再覆盖那份已作废的 `v7_robust_new`，
     避免「新旧同文件名、看不出是哪一代」。

输出 reports/v7_robust_d10.json
"""
from __future__ import annotations
import json, subprocess, sys
from pathlib import Path

sys.path.insert(0, r"E:/quant-dragon")
from config import v7 as V

ROOT = Path(r"E:/quant-dragon")
CACHE = "data/backtest/cache/marketx_live.pkl"   # ★ 与现行基准同一文件（D10 修）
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
    # ★ D10：串行。原 `ThreadPoolExecutor(max_workers=2)` 会让两个回测各占 ~8.8 GB
    #   互拖到几乎零推进；16 组跑下来比串行更慢，且容易把机器拖死。
    for item in GROUPS:
        tag, res = run(item)
        rows.append({"tag": tag, **res})
        print(tag, res, flush=True)
    rows = [r for r in rows if "cum" in r]
    base = next((r for r in rows if r["tag"] == "base"), None)
    cums = sorted(r["cum"] for r in rows)
    pct = lambda x: cums[int((len(cums)-1)*x)]
    base_rank = sorted([r["cum"] for r in rows]).index(base["cum"]) / (len(rows)-1) * 100 if base else None
    out = ROOT / "reports" / "v7_robust_d10.json"
    out.write_text(json.dumps({"rows": rows, "median": pct(0.5), "p05": pct(0.05), "p95": pct(0.95),
                               "base_rank_pct": round(base_rank, 1) if base_rank is not None else None},
                              ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[done] median={pct(0.5)} p05={pct(0.05)} p95={pct(0.95)} base_rank={base_rank:.0f}%")
    return 0
if __name__ == "__main__":
    raise SystemExit(main())
