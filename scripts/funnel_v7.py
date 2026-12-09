#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v7 选股漏斗（**直接复用 pick_v7 的内置打点**，保证与生产完全一致）。

做法：调用 `pick_v7.py --funnel-out`，读它逐层记录的 stages，再渲染成表格/JSON。
输出：reports/funnel_v7.json {date, layers:[{stage, name(规则), level(股票池/大盘/板块/个股), left, cut, cut_codes}]}。
注意：cut_codes 是「本层剔除」的股票，不是剩余股票。
"""
from __future__ import annotations
import json, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "reports" / "funnel_raw.json"
OUT = ROOT / "reports" / "funnel_v7.json"



# 层级归属：大盘 / 板块 / 个股（股票池为基础过滤）
LEVEL = {
    "S1": "股票池", "S2": "股票池", "S0": "股票池",
    "S3": "板块", "S4": "板块", "S5": "板块", "S6": "板块", "S7": "板块", "S8": "板块",
    "S31": "板块", "S32": "个股",
    "S27": "大盘", "S30": "大盘",
}
for _sid in ("S9","S10","S11","S12","S13","S14","S15","S16","S17","S18","S19",
             "S20","S29","S21","S22","S23","S24","S25","S26","S28"):
    LEVEL[_sid] = "个股"


def main() -> int:
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "pick_v7.py"),
                        "--funnel-out", str(RAW),
                        "--out", str(ROOT / "artifacts" / "funnel_pick.json")],
                       cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if not RAW.exists():
        print("pick_v7 未产出漏斗（检查脚本）：" + (r.stderr or "")[-300:], file=sys.stderr)
        return 2
    d = json.loads(RAW.read_text(encoding="utf-8"))
    stages = d.get("stages") or []
    layers = []
    for st in stages:
        layers.append({
            "stage": st.get("stage"),
            "name": st.get("label") or st.get("stage"),
            "level": LEVEL.get(str(st.get("stage")), "其他"),
            "left": st.get("remain"),
            "cut": st.get("cut"),
            "cut_codes": [f"{x.get('name') or x.get('code')}({x.get('code')})" for x in (st.get("codes") or [])],
        })
    out = {"date": d.get("date"), "market": d.get("market"), "universe": d.get("universe"),
           "survivors": d.get("survivors"), "layers": layers}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"=== v7 选股漏斗 · 基准日 {out['date']}（来自 pick_v7 内置打点）===")
    for L in layers:
        print(f"{L['name'][:26]:<28} {L['left']:>6}  剔除 {L['cut']:>6}")
        if L["cut_codes"] and (L["cut"] or 0) <= 10:
            print("      本层剔除：" + "、".join(L["cut_codes"]))
        elif 0 < (L["left"] or 0) < 10:
            print("      （剩余明细未打点，仅数字）")
    print(f"存活 {out['survivors']} 只")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
