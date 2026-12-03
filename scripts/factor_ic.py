# -*- coding: utf-8 -*-
"""因子体检：IC / ICIR / Newey-West t / 分位价差 / 覆盖度 / 分折稳定性。

方法（与 2026-11-12 之前的差异）
--------------------------------
旧版只算「日度 Spearman IC 均值 + IC>0 占比」，无法回答三个问题：
这个因子在多少样本上有效？重叠标签下 t 值是否可信？最高分位是否真的更强？

本版固定做六件事：

1. **覆盖度**：因子非空样本 / 有标签样本。低于 0.5 的因子排序不可信；
2. **日度横截面 IC**：每个信号日对当日候选做 Spearman 秩相关（标签 = T+1 开盘
   至 T+3 开盘的复权收益 − 上证同期）；
3. **ICIR**：IC 均值 / IC 标准差，衡量「方向是否稳定」而非「幅度是否大」；
4. **Newey-West t**：T+3 重叠标签使相邻日 IC 自相关，普通 t 会虚高，
   按 lag=5 做 HAC 调整；
5. **分位价差**：按因子值分 5 组，看 Q5−Q1 的平均超额与单调性 ——
   IC 显著但价差为负，说明高分位反而更差；
6. **BH-FDR**：一次体检数十个因子，用 Benjamini-Hochberg 控制多重检验假阳性；
7. **IC 衰减**（`--decay`）：同一因子在 T+2/3/5/10 上的 IC、半衰期与末/首比，
   用来判断它支持多长持有期。

运行：`python scripts/factor_ic.py`（可选 `--top 40 --q 5 --min-coverage 0.5`；
      `--decay` 额外算 T+2/3/5/10 的 IC 衰减；`--start/--end` 只跑指定窗口，用于快速回归）
产物：`artifacts/factor_ic.json`

⚠ 本脚本只做统计描述，不判断「能不能上线」；IC 显著 ≠ 可交易。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from quant.factors import evaluate as EV
import scripts.excess_model as EM
from scripts.backtest_report import FOLDS, load_panel

METHOD = {
    "label": "T+1 开盘 → T+3 开盘复权收益 − 上证同期",
    "ic": "逐日横截面 Spearman 秩相关（每日等权）",
    "t": "Newey-West HAC，lag=5（重叠标签自相关调整）",
    "quantile": "按因子值分 q 组，组内等权，跨日平均",
    "multiple_testing": "Benjamini-Hochberg FDR（对全部因子）",
    "decay": "同一因子在 T+2/3/5/10 开盘标签上的 IC；半衰期=首次降到首周期一半的周期",
    "note": "统计描述，不构成可交易结论；样本外稳定性看 folds",
}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--top", type=int, default=24, help="控制台展示前 N 个因子")
    ap.add_argument("--q", type=int, default=5, help="分位组数")
    ap.add_argument("--min-n", type=int, default=5, help="单日最少候选数")
    ap.add_argument("--feature-set", choices=("v2", "research"), default="v2",
                    help="v2=现有 37 维；research=37 维 + 23 个候选因子")
    ap.add_argument("--min-coverage", type=float, default=0.0,
                    help="低于该覆盖度的因子不进入排序（仍写入 JSON）")
    ap.add_argument("--start", default=None, help="起始交易日（YYYYMMDD）；默认取最早缓存")
    ap.add_argument("--end", default=None, help="结束交易日（YYYYMMDD）；默认最近已完成交易日")
    ap.add_argument("--decay", action="store_true",
                    help="额外计算 IC 衰减（需要多周期标签，加载会更慢）")
    ap.add_argument("--horizons", default="2,3,5,10", help="衰减周期（T+h 开盘），逗号分隔")
    ap.add_argument("--out", default="artifacts/factor_ic.json")
    a = ap.parse_args()

    hs = tuple(int(x) for x in a.horizons.split(",") if x.strip())
    print("[1/3] 加载 v2 面板…", flush=True)
    research = a.feature_set == "research"
    aux = EM.load_ext_aux(with_alt=research)
    days, _mkt, _idxmap, rows = load_panel(start=a.start, end=a.end, aux=aux,
                                           horizons=hs if a.decay else None)
    feats = EM.FEATURES_RESEARCH if research else EM.FEATURES_V2
    print(f"      {len(rows)} 日 / {sum(len(v) for v in rows.values())} 候选 / "
          f"{len(feats)} 因子", flush=True)

    print("[2/3] 逐因子体检（IC / NW-t / 分位 / 分折）…", flush=True)
    results = [EV.evaluate(rows, days, f, folds=FOLDS, q=a.q, min_n=a.min_n)
               for f in feats]
    qvals = EV.benjamini_hochberg([r["ic"].get("p_nw") for r in results])
    for rec, q in zip(results, qvals):
        rec["fdr_q"] = q

    if a.decay:
        print(f"[2b/3] IC 衰减（周期 {list(hs)}）…", flush=True)
        for rec in results:
            rec["decay"] = EV.ic_decay(rows, days, rec["factor"], horizons=hs,
                                       min_n=a.min_n)

    usable = [r for r in results if r["coverage"]["ratio"] >= a.min_coverage]
    usable.sort(key=lambda r: -(abs(r["ic"]["mean"] or 0)))

    print("[3/3] 汇总…", flush=True)
    print(f"\n{'因子':16s}{'覆盖':>7s}{'IC':>8s}{'ICIR':>7s}{'NW-t':>7s}"
          f"{'FDR-q':>7s}{'IC>0':>7s}{'Q5-Q1':>9s}{'单调':>7s}{'强度':>8s}")
    for r in usable[:a.top]:
        ic = r["ic"]
        qp = r["quantile"]
        spread = f"{qp['spread'] * 100:+.2f}%" if qp.get("spread") is not None else "—"
        mono = f"{qp['monotonic']:+.2f}" if qp.get("monotonic") is not None else "—"
        print(f"{r['factor']:16s}{r['coverage']['ratio'] * 100:>6.0f}%"
              f"{(ic['mean'] or 0):>+8.4f}{(ic['ir'] if ic['ir'] is not None else 0):>7.2f}"
              f"{(ic['t_nw'] if ic['t_nw'] is not None else 0):>7.2f}"
              f"{(r['fdr_q'] if r['fdr_q'] is not None else 1):>7.3f}"
              f"{(ic['pos_ratio'] or 0):>6.1f}%{spread:>9s}{mono:>7s}{r['strength']:>8s}")

    if a.decay:
        print(f"\nIC 衰减（按 |IC{hs[0]}| 排序，前 {a.top}）")
        print(f"{'因子':16s}" + "".join(f"{'IC' + str(h):>9s}" for h in hs)
              + f"{'半衰期':>8s}{'末/首':>8s}")
        dec = sorted(results, key=lambda r: -(
            abs(r["decay"]["ic"].get(str(hs[0]), {}).get("mean") or 0)))
        for r in dec[:a.top]:
            cells = ""
            for h in hs:
                v = r["decay"]["ic"].get(str(h), {}).get("mean")
                cells += f"{v:>+9.4f}" if v is not None else f"{'—':>9s}"
            hl = r["decay"]["half_life"]
            ratio = r["decay"]["decay_ratio"]
            print(f"{r['factor']:16s}{cells}{(str(hl) if hl else '—'):>8s}"
                  f"{(f'{ratio:+.2f}' if ratio is not None else '—'):>8s}")

    counts = {k: sum(1 for r in results if r["strength"] == k)
              for k in ("显著", "边际", "不显著", "无横截面差异", "无样本")}
    low_cov = [r["factor"] for r in results if r["coverage"]["ratio"] < 0.5]
    print(f"\n强度分布：{counts}；FDR q<0.1 的因子 "
          f"{sum(1 for r in results if (r['fdr_q'] or 1) < 0.1)} 个")
    if low_cov:
        print(f"⚠ 覆盖度 < 50%：{', '.join(low_cov)}（排序前先看样本是否够）")

    out = ROOT / a.out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({
        "method": METHOD,
        "features": list(feats),
        "folds": [list(f) for f in FOLDS],
        "window": [a.start, a.end],
        "decay_horizons": list(hs) if a.decay else None,
        "n_days": len(rows),
        "n_rows": sum(len(v) for v in rows.values()),
        "results": results,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"结果 → {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
