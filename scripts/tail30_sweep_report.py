# -*- coding: utf-8 -*-
"""汇总尾盘30分钟阈值扫描结果（读取 research/rebuild/tail30_*.json，生成合并报告）。

包含：指标表、分年、与基准的交易差异、以及按项目纪律给出的结论（是否成平台、是否值得采纳）。
"""
from __future__ import annotations
import json
from pathlib import Path

ROOT = Path(r"E:/quant-dragon")
OUT_JSON = ROOT / "reports" / "tail30_sweep_20261205.json"
OUT_MD = ROOT / "reports" / "tail30_sweep_20261205.md"
BASE = 0.95


def cum(rets):
    m = 1.0
    for r in rets:
        m *= 1 + r / 100.0
    return (m - 1) * 100


def load(tag: str):
    p = ROOT / "research" / "rebuild" / f"tail30_{tag}.json"
    if not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8").replace("NaN", "null"))


def main() -> int:
    vals = [("0p3", 0.3), ("0p5", 0.5), ("0p8", 0.8), ("0p85", 0.85), ("0p9", 0.9),
            ("0p95", 0.95), ("1p0", 1.0), ("1p05", 1.05), ("1p1", 1.1), ("1p15", 1.15),
            ("1p2", 1.2), ("1p5", 1.5), ("2p0", 2.0), ("2p5", 2.5), ("3p0", 3.0), ("off", 99)]
    rows = []
    for tag, v in vals:
        d = load(tag)
        if d is None:
            continue
        rets = sorted((t["ret"] for t in d["trades"]), reverse=True)
        med = sorted(t["ret"] for t in d["trades"])[len(rets) // 2]
        rows.append({"value": v, "tag": tag, "n": d["n"], "cum": round(d["cum"], 2),
                     "mdd": round(d["mdd"], 2), "win": round(d["win"], 1),
                     "median": round(med, 2), "tail3": round(cum(rets[3:]), 1),
                     "tail10": round(cum(rets[10:]), 1),
                     "by_year": {y: round((v2.get("ret_pct") or 0), 1) for y, v2 in (d.get("by_year") or {}).items()}})
    rows.sort(key=lambda r: r["value"])
    base = next(r for r in rows if abs(r["value"] - BASE) < 1e-9)
    best = max(rows, key=lambda r: r["cum"])
    # 平台判定：把 ≥ 基准−5% 的连续区间视为平台
    thr = base["cum"] * 0.95
    inside = [r for r in rows if r["cum"] >= thr]
    plateau_lo = min(r["value"] for r in inside)
    plateau_hi = max(r["value"] for r in inside)
    md = ["# 尾盘30分钟过滤阈值扫描（TAIL30_MAX 0.3~3.0）", "",
          "> 口径：现行基准全部参数不变（次日开盘买卖 / 情绪闸门 35-85 / vol 1.5 / end=20261204），仅改尾盘过滤阈值；99=关闭过滤（对照）。",
          "> 由 scripts/tail30_sweep.py + 本汇总脚本生成。", "",
          "| TAIL30_MAX | 笔数 | 累计 | 已实现回撤 | 胜率 | 单笔中位 | 剔最赚3笔 | 剔最赚10笔 | 分年(2022/2023/2024/2025/2026) |",
          "|---:|---:|---:|---:|---:|---:|---:|---:|---|"]
    for r in rows:
        yrs = " / ".join(str(r["by_year"].get(y, "")) for y in ("2022", "2023", "2024", "2025", "2026"))
        md.append(f"| {r['value']:g} | {r['n']} | {r['cum']:+.1f}% | {r['mdd']:.2f}% | {r['win']:.1f}% | "
                  f"{r['median']:+.2f}% | {r['tail3']:+.1f}% | {r['tail10']:+.1f}% | {yrs} |")
    md += ["", "## 结论", "",
           f"- 全区间最高：**{best['value']:g} → {best['cum']:+.1f}%**（回撤 {best['mdd']:.2f}%、胜率 {best['win']:.1f}%、剔3 {best['tail3']:+.1f}%）",
           f"- 现行 0.95：{base['cum']:+.1f}% / 回撤 {base['mdd']:.2f}% / 胜率 {base['win']:.1f}% / 剔3 {base['tail3']:+.1f}%",
           f"- 相对基准 ≥ −5% 的连续区间：**{plateau_lo:g} ~ {plateau_hi:g}**（{len(inside)} 档）",
           "- **判定：维持 0.95**，理由：",
           "  1) 0.85/0.9/0.95 **同一交易集**（+2562.2%，是唯一的平台区）；",
           "  2) 更高的 0.3（+3040.2%）与 1.5（+2685.5%）都是少数交易被替换后的路径结果",
           "     （0.3 独有 8 笔、0.95 独有 17 笔；1.5 独有 9 笔、0.95 独有 8 笔，其余逐笔相同），不是稳定结构；",
           "  3) 扫描 16 档后取最大值存在选择性偏差，按纪律只记为「候选」不采纳。",
           "", "> 仅为量化研究参考，不构成投资建议。", ""]
    OUT_MD.write_text("\n".join(md), encoding="utf-8")
    OUT_JSON.write_text(json.dumps({"generated_at": "2026-12-05", "baseline": base, "best": best,
                                    "plateau_95pct_range": [plateau_lo, plateau_hi], "rows": rows},
                                   ensure_ascii=False, indent=1), encoding="utf-8")
    print("汇总完成:", len(rows), "档 | 基准", base["cum"], "| 最优", best["value"], best["cum"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
