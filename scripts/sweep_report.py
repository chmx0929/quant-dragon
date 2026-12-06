#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 `reports/v7_sweep_*.json` 汇总成 markdown 表（含基准行与"相对基准"列）。

为什么单独一个脚本：参数结论是要贴进文档的，手抄 20 行数字必然出错
（本项目已有"文档数字漂移"的前科）。这里只读磁盘上的实验产物，不重算任何东西。
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# 扫描时的基准（5000 万地板口径）。采纳 1 亿后 `v7_base_latest.json` 已换成新基准，
# 所有 Δ 仍必须相对**扫描时**的基准，否则会把"相对旧基准的改进"错标成"相对新基准"。
BASE = ROOT / "reports" / "archive" / "v7_base_515_20261206.json"
OUT = ROOT / "reports" / "v7_sweep_table.md"


def _rows() -> list[dict]:
    base = json.loads(BASE.read_text(encoding="utf-8"))
    import numpy as np
    rets = np.array([t["ret"] for t in base["trades"]]) / 100.0
    rows = [{
        "id": "BASE（扫描基准）", "desc": "5000 万地板 / 116 笔 / +515.00%", "n": base["n"],
        "cum": base["cum"], "mdd": base["mdd"],
        "median": round(float(np.median(rets)) * 100, 3),
        "win": base["win"], "t": round(float(rets.mean() / (rets.std(ddof=1) / len(rets) ** 0.5)), 2),
        "excl_top10": round(float((np.prod(1 + np.sort(rets)[:-10]) - 1) * 100), 1),
        "by_year": {y: v.get("ret_pct") for y, v in base["by_year"].items()},
    }]
    for p in sorted(ROOT.glob("reports/v7_sweep_*.json")):
        if p.name == "v7_sweep_table.md":
            continue
        d = json.loads(p.read_text(encoding="utf-8"))
        for vid, v in d.items():
            if v.get("error") or v.get("cum") is None:
                continue
            rows.append({**v, "group": p.stem.replace("v7_sweep_", "")})
    return rows


def main() -> int:
    rows = _rows()
    base = rows[0]
    L = ["| 变体 | 说明 | 笔数 | Δ笔数 | 累计(毛)% | Δ vs 基准(pp) | 回撤% | 中位% | 胜率% | t | 剔10笔% |",
         "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for r in rows:
        d = r["cum"] - base["cum"]
        dn = r["n"] - base["n"]
        L.append(f"| `{r['id']}` | {r['desc']} | {r['n']} | {dn:+d} | {r['cum']:+.2f} | {d:+.2f} | "
                 f"{r['mdd']:.2f} | {r['median']:+.3f} | {r['win']:.1f} | {r['t']:.2f} | "
                 f"{r['excl_top10']:+.1f} |")
    L += ["", "| 变体 | 2022 | 2023 | 2024 | 2025 | 2026 |", "|---|---:|---:|---:|---:|---:|"]
    for r in rows:
        by = r.get("by_year") or {}
        L.append(f"| `{r['id']}` | " + " | ".join(
            f"{by.get(y):+.1f}" if isinstance(by.get(y), (int, float)) else "—"
            for y in ("2022", "2023", "2024", "2025", "2026")) + " |")
    OUT.write_text("\n".join(L), encoding="utf-8")
    print("\n".join(L))
    print(f"\n→ {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
