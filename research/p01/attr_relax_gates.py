# -*- coding: utf-8 -*-
"""P01 放宽/关闭板块与概念约束：全路径回放（研究用）。

run: python research/p01/attr_relax_gates.py
output: reports/attr_gate_relax/*.json
"""
import json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]; sys.path.insert(0,str(ROOT))


def main():
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace'); sys.stderr.reconfigure(encoding='utf-8', errors='replace')
    except Exception: pass
    from research.rebuild import verify_factorial_direct as v
    from research.rebuild import v7_frontier as study
    w=study.read(ROOT/"reports/v7_factorial/union_summary.json")["selected"]["unrestricted_net"]
    cases=[
     ("baseline", {}),
     ("no_concept", {"entry_overrides": {"concept_mode": 0}}),
     ("no_sector_align", {"entry_overrides": {"align_mode": 0}}),
     ("relax_sector_above_updown", {"entry_overrides": {"sector_above_off": 1, "sector_updown_off": 1}}),
     ("no_sector_gates", {"entry_filter_name": "base__bull_5_20_60__any", "entry_overrides": {"align_mode": 0, "sector_above_off": 1, "sector_updown_off": 1}}),
     ("no_sector_no_concept", {"entry_filter_name": "base__bull_5_20_60__any", "entry_overrides": {"concept_mode": 0, "align_mode": 0, "sector_above_off": 1, "sector_updown_off": 1}}),
    ]
    for name,kw in cases:
        out=ROOT/"reports/attr_gate_relax"/f"{name}.json"; out.parent.mkdir(parents=True,exist_ok=True)
        try:
            v.run(w["buy"],w["sell"],out,risk_index=w["risk_index"],warmup_mode="legacy",**kw)
            d=json.loads(out.read_text(encoding="utf-8"))
            print(name,{k:d.get(k) for k in ("n","cum","net_cum","mdd","win")},flush=True)
        except Exception as e:
            print(name,"FAIL",type(e).__name__,str(e)[:300],flush=True)

if __name__ == "__main__":
    main()
