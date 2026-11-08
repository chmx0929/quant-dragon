# -*- coding: utf-8 -*-
"""六环节状态扫描：把「和机构的差距」变成可跟踪的指标。

对应 docs/AGENT_ORG.md 的六个环节：
  Universe / Alpha / Validation / Portfolio / Synthesis / Execution

只读，不改任何配置；输出 Markdown 表 + artifacts/org_status.json，
供每周复盘与自动化任务使用。

用法：python scripts/org_status.py
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _read(p: Path, default=""):
    try:
        return p.read_text(encoding="utf-8")
    except Exception:  # noqa: BLE001
        return default


def main() -> int:
    im = _read(ROOT / "scripts" / "institutional_model.py")
    st = json.loads(_read(ROOT / "artifacts" / "org_status.json", "{}") or "{}")

    # Universe：候选池与放宽开关
    relaxed = "--screen" in im and "relaxed" in im
    candidates = None
    for f in ("_relaxed.log", "_top5.log"):
        txt = _read(ROOT / "artifacts" / f)
        m = re.search(r"PIT 研究集：\d+ 日 / ([\d,]+) 候选", txt)
        if m:
            candidates = int(m.group(1).replace(",", ""))
            break

    # Alpha：IC 体检
    ic = json.loads(_read(ROOT / "artifacts" / "factor_ic.json", "{}") or "{}")
    ic_rows = ic.get("results") or []
    strong = [r for r in ic_rows if abs(r.get("all_ic") or 0) >= 0.05]
    two_fold = 0
    for r in ic_rows:
        pos = sum(1 for k in ("2025H1", "2025H2", "2026")
                  if (r.get(k) or {}).get("ic", 0) > 0)
        if pos >= 2:
            two_fold += 1

    # Validation：embargo / seed
    has_embargo = "embargo" in im.lower()
    has_seed = "--seed" in im or "random_state" in im
    stride = "--train-stride" in im

    # Portfolio：多持仓与约束
    has_topn = "--top-n" in im
    has_indcap = "--ind-cap" in im
    has_optimizer = "scipy.optimize" in im or "SLSQP" in im

    # Synthesis：融合选项
    fusions = re.findall(r'--fusion"\s*,\s*choices=\(([^)]+)\)', im)
    fusion = fusions[0] if fusions else "—"

    rows = [
        ("Universe", "流动性 + Piotroski 质量分",
         f"7 条规则；relaxed={'是' if relaxed else '否'}；候选 {candidates or '—'}",
         "缺质量分", "P1"),
        ("Alpha", "标准化/缩尾 + 行业/Size 残差 + IC>0.05",
         f"IC|≥0.05 因子 {len(strong)} 个；两折同号 {two_fold} 个",
         "缺中性化", "P0"),
        ("Validation", "purged + embargo + 多 seed",
         f"purge={stride}；embargo={'有' if has_embargo else '无'}；seed={'有' if has_seed else '无'}",
         "缺 embargo/多 seed", "P0"),
        ("Portfolio", "100–300 只 + 风险模型 + 优化器",
         f"top-n={'有' if has_topn else '无'}；ind-cap={'有' if has_indcap else '无'}；"
         f"优化器={'有' if has_optimizer else '无'}",
         "Top1 等权，无优化器", "P1"),
        ("Synthesis", "ICIR / GBDT 集成", f"fusion={fusion}", "等权已最优", "P2"),
        ("Execution", "冲击模型 + 拆单", "固定 0.15% 滑点 + 1% ADV", "N/A（资金量小）", "—"),
    ]
    print("| 环节 | 机构做法 | 我们现状 | 差距 | 优先级 |")
    print("|---|---|---|---|---|")
    for r in rows:
        print("| " + " | ".join(str(x) for x in r) + " |")
    out = {"rows": [dict(zip(("stage", "institution", "ours", "gap", "priority"), r))
                    for r in rows],
           "candidates": candidates, "strong_ic": len(strong), "two_fold_ic": two_fold}
    (ROOT / "artifacts" / "org_status.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n→ artifacts/org_status.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
