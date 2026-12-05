# -*- coding: utf-8 -*-
"""分段验证（walk-forward 简化版）：同一套参数在训练段与测试段是否都成立。

比较对象：
  base     现行（D10：sent_hold=95, turn_ratio_max=3.0, dump_vol_mult=1.5, min_sec_ret5=3, tail30=0.95）
  alt_a    sent_hold=85（旧值）
  alt_b    turn_ratio_max=4.0（更松）
  alt_c    turn_ratio_max=2.0（更紧）
  alt_d    min_sec_ret5=2.0
每套各跑两段：train 20220104~20240630、test 20240701~20261204。
"""
import json, subprocess, sys
from pathlib import Path
sys.path.insert(0, r"E:/quant-dragon")
from config import v7 as V
ROOT = Path(r"E:/quant-dragon")
CACHE = "data/backtest/cache/marketx_20220104_20261204.pkl"
CASES = {
    "base": [],
    "alt_senth85": ["--sent-hold", "85"],
    "alt_turn40": ["--turn-ratio-max", "4.0"],
    "alt_turn20": ["--turn-ratio-max", "2.0"],
    "alt_minsec2": ["--min-sec-ret5", "2.0"],
}
PERIODS = {"train": ("20220104", "20240630"), "test": ("20240701", "20261204")}
out_rows = {}
for tag, extra in CASES.items():
    out_rows[tag] = {}
    for pn, (st, en) in PERIODS.items():
        out = f"reports/_wf_{tag}_{pn}.json"
        cmd = V.as_command(cache=CACHE, out=out, end=en).split() if False else V.as_command(cache=CACHE, out=out, end=en).split()
        i = cmd.index("--out")
        cmd = cmd[:i] + ["--start", st] + extra + cmd[i:]
        r = subprocess.run(" ".join(cmd), shell=True, capture_output=True, text=True, encoding="utf-8", errors="replace")
        p = ROOT / out
        if not p.exists():
            out_rows[tag][pn] = {"error": (r.stderr or "")[-150:]}
            continue
        d = json.loads(p.read_text(encoding="utf-8").replace("NaN", "null"))
        out_rows[tag][pn] = {"n": d["n"], "cum": round(d["cum"], 2), "mdd": round(d["mdd"], 2), "win": round(d["win"], 1)}
        print(tag, pn, out_rows[tag][pn], flush=True)
(ROOT / "reports/walkforward_20261205.json").write_text(json.dumps(out_rows, ensure_ascii=False, indent=1), encoding="utf-8")
print("[done]")
