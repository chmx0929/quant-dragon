# -*- coding: utf-8 -*-
"""因子 IC / IR 体检：扩充因子库后，逐个看谁真有横截面预测力。

方法：每个信号日，对当日候选计算「因子值 vs 未来 T+3 相对上证超额」的
Spearman 秩相关（日度 IC），再按折汇总均值、标准差、IR（均值/标准差）、
IC>0 占比。样本仅 7 千级，IC 普遍偏低是正常的；重点看**跨折稳定性**。

运行：python scripts/factor_ic.py
产物：artifacts/factor_ic.json
"""
from __future__ import annotations

import json
import math
import statistics
import sys
from pathlib import Path

import numpy as np
from scipy.stats import spearmanr

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scripts.backtest_report import FOLDS, load_panel
import scripts.excess_model as EM


def main() -> int:
    print("[1/3] 加载 v2 面板…", flush=True)
    aux = EM.load_ext_aux()
    days, mkt, idxmap, rows = load_panel(aux=aux)
    feats = EM.FEATURES_V2
    print(f"      {len(rows)} 日 / {sum(len(v) for v in rows.values())} 候选 / {len(feats)} 因子", flush=True)

    print("[2/3] 逐日横截面 IC…", flush=True)
    daily = {f: [] for f in feats}
    for k, rr in rows.items():
        if len(rr) < 5:
            continue
        y = [r["excess"] for r in rr]
        for f in feats:
            x = [EM._num(r.get(f)) for r in rr]
            pair = [(a, b) for a, b in zip(x, y) if a == a and b == b]
            if len(pair) < 5 or len({a for a, _ in pair}) < 2:
                continue
            c = spearmanr([a for a, _ in pair], [b for _, b in pair]).correlation
            if c is not None and math.isfinite(c):
                daily[f].append((days[k], c))

    print("[3/3] 按折汇总…", flush=True)
    out = []
    for f in feats:
        rec = {"factor": f}
        for fname, _tr, te_start, te_end in FOLDS:
            vals = [c for d, c in daily[f] if te_start <= d <= te_end]
            if not vals:
                rec[fname] = None
                continue
            mu = statistics.fmean(vals)
            sd = statistics.stdev(vals) if len(vals) > 1 else 0
            rec[fname] = {"ic": round(mu, 4), "ir": round(mu / sd, 2) if sd else None,
                          "pos": round(100 * sum(1 for v in vals if v > 0) / len(vals), 1),
                          "n": len(vals)}
        vals_all = [c for _, c in daily[f]]
        rec["all_ic"] = round(statistics.fmean(vals_all), 4) if vals_all else None
        rec["all_n"] = len(vals_all)
        out.append(rec)
    out.sort(key=lambda r: -(abs(r["all_ic"] or 0)))
    print(f"\n{'因子':16s}{'全样本IC':>10s}{'2025H1':>10s}{'2025H2':>10s}{'2026':>10s}{'IC>0占比':>10s}")
    for r in out[:24]:
        def g(k):
            v = r.get(k)
            return f"{v['ic']:+.3f}" if v else "—"
        print(f"{r['factor']:16s}{(r['all_ic'] or 0):>+10.4f}{g('2025H1'):>10s}"
              f"{g('2025H2'):>10s}{g('2026'):>10s}"
              f"{(r['2025H1']['pos'] if r.get('2025H1') else 0):>9.1f}%")
    p = ROOT / "artifacts" / "factor_ic.json"
    p.write_text(json.dumps({"features": feats, "results": out}, ensure_ascii=False, indent=2),
                 encoding="utf-8")
    print(f"结果 → {p.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
