# -*- coding: utf-8 -*-
"""六环节状态扫描：把「和机构的差距」变成可跟踪的指标。

对应 docs/AGENT_ORG.md 的六个环节：
  Universe / Alpha / Validation / Portfolio / Synthesis / Execution

只读，不改任何配置；输出 Markdown 表 + artifacts/org_status.json，
供每周复盘与自动化任务使用。

★ 2026-11-14 修 P1（扫描器自身的假阴性）：
  本脚本此前固定读 scripts/institutional_model.py，而该文件 2026-11-08 已整体移到
  research/institutional/ ⇒ `_read` 静默返回 ""，于是 purge/embargo/top-n/ind-cap/fusion
  五项全被判「无」。2026-11-09 的周报因此把「已实现的功能」报成「缺失」。现在：
    1. 先找 research/institutional/，旧路径仅作回退；
    2. 主文件缺失时**不输出「无」**，改记「未知」+ stderr 告警 + 退出码 1（fail-closed）；
    3. 参数判定附**默认值**（`--top-n` 有参数但默认 1 ≠ 已启用多持仓），避免反向高报。

用法：python scripts/org_status.py
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# 主路径在前，旧路径仅回退（2026-11-08 机构式 B 整体移入 research/）。
MODEL_PATHS = (
    ROOT / "research" / "institutional" / "institutional_model.py",
    ROOT / "scripts" / "institutional_model.py",
)


def _read(p: Path, default=""):
    try:
        return p.read_text(encoding="utf-8")
    except Exception:  # noqa: BLE001
        return default


def _load_model() -> tuple[str, Path | None]:
    """返回 (源码, 路径)；找不到时路径为 None（由调用方 fail-closed）。"""
    for p in MODEL_PATHS:
        txt = _read(p)
        if txt:
            return txt, p
    return "", None


def _flag(src: str, name: str) -> tuple[bool, str]:
    """参数是否存在 + 其默认值文本。找不到 default 时返回 "—"。"""
    if not src:
        return False, "—"
    m = re.search(rf'add_argument\("{re.escape(name)}"[^)]*?default=([^,)]+)',
                  src, re.S)
    if m:
        return True, m.group(1).strip()
    return (f'"{name}"' in src), "—"


def main() -> int:
    im, im_path = _load_model()
    known = im_path is not None
    if known:
        print(f"[org] 模型源：{im_path.relative_to(ROOT)}", file=sys.stderr)
    else:
        print("[org] ⚠ 未找到 institutional_model.py（已查 research/institutional/ 与 "
              "scripts/）⇒ 模型相关判据记「未知」，不记「无」", file=sys.stderr)

    def fmt(cond: bool, default: str = "") -> str:
        """三态：未知 / 是（默认 x）/ 否 —— 缺源时不把「不知道」说成「没有」。"""
        if not known:
            return "未知"
        if not cond:
            return "否"
        return f"是（默认 {default}）" if default and default != "—" else "是"

    # Universe：候选池与放宽开关
    relaxed = known and "relaxed" in im
    candidates = None
    candidates_src = "—"
    for f in ("_relaxed.log", "_top5.log"):
        txt = _read(ROOT / "artifacts" / f)
        m = re.search(r"PIT 研究集：\d+ 日 / ([\d,]+) 候选", txt)
        if m:
            candidates = int(m.group(1).replace(",", ""))
            candidates_src = f"artifacts/{f}"
            break

    # Alpha：IC 体检（与模型文件无关，读已落盘产物）
    # ★ 2026-11-14：factor_ic.py 的产物结构已从 {all_ic, 2025H1.ic, ...} 改为
    #   {ic.mean, folds.<折>.mean}，本脚本旧解析永远读出 0（假「0 个显著」）。
    #   两套键都认，避免产物升级后静默归零。
    ic = json.loads(_read(ROOT / "artifacts" / "factor_ic.json", "{}") or "{}")
    ic_rows = ic.get("results") or []

    def _ic_mean(row: dict, fold: str | None = None):
        node = row if fold is None else (row.get("folds") or {}).get(fold) or {}
        if "all_ic" in row and fold is None:
            return row.get("all_ic")
        if node.get("n") in (0, None) and fold is not None:
            return None
        return (node.get("ic") or {}).get("mean") if fold is None else node.get("mean")

    strong = [r for r in ic_rows if abs(_ic_mean(r) or 0) >= 0.05]
    two_fold = 0
    for r in ic_rows:
        pos = sum(1 for k in ("2025H1", "2025H2", "2026")
                  if (_ic_mean(r, k) or 0) > 0)
        if pos >= 2:
            two_fold += 1

    # Validation：purge / embargo / seed / stride
    has_purge, purge_def = _flag(im, "--purge-days")
    has_embargo, embargo_def = _flag(im, "--embargo-days")
    has_stride, stride_def = _flag(im, "--train-stride")
    has_seed = "random_state" in im

    # Portfolio：多持仓与约束
    has_topn, topn_def = _flag(im, "--top-n")
    has_indcap, indcap_def = _flag(im, "--ind-cap")
    has_optimizer = "scipy.optimize" in im or "SLSQP" in im

    # Synthesis：融合选项
    fusions = re.findall(r'--fusion"\s*,\s*choices=\(([^)]+)\)', im)
    fusion = fusions[0] if fusions else "—"

    gap = "待核（模型文件缺失）" if not known else ""
    rows = [
        ("Universe", "流动性 + Piotroski 质量分",
         f"7 条规则；relaxed={fmt(relaxed)}；候选 {candidates if candidates is not None else '—'}",
         gap or "缺质量分", "P1"),
        ("Alpha", "标准化/缩尾 + 行业/Size 残差 + IC>0.05",
         f"IC|≥0.05 因子 {len(strong)} 个；两折同号 {two_fold} 个",
         gap or "缺中性化", "P0"),
        ("Validation", "purged + embargo + 多 seed",
         f"purge={fmt(has_purge, purge_def)}；embargo={fmt(has_embargo, embargo_def)}；"
         f"stride={fmt(has_stride, stride_def)}；seed={fmt(has_seed)}",
         gap or "缺 embargo/多 seed", "P0"),
        ("Portfolio", "100–300 只 + 风险模型 + 优化器",
         f"top-n={fmt(has_topn, topn_def)}；ind-cap={fmt(has_indcap, indcap_def)}；"
         f"优化器={fmt(has_optimizer)}",
         gap or "Top1 等权，无优化器", "P1"),
        ("Synthesis", "ICIR / GBDT 集成", f"fusion={fusion}", gap or "等权已最优", "P2"),
        ("Execution", "冲击模型 + 拆单", "固定 0.15% 滑点 + 1% ADV", "N/A（资金量小）", "—"),
    ]
    print("| 环节 | 机构做法 | 我们现状 | 差距 | 优先级 |")
    print("|---|---|---|---|---|")
    for r in rows:
        print("| " + " | ".join(str(x) for x in r) + " |")
    out = {"rows": [dict(zip(("stage", "institution", "ours", "gap", "priority"), r))
                    for r in rows],
           "candidates": candidates, "candidates_source": candidates_src,
           "strong_ic": len(strong), "two_fold_ic": two_fold,
           "model_path": str(im_path.relative_to(ROOT)) if im_path else None,
           "known": known}
    (ROOT / "artifacts" / "org_status.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n→ artifacts/org_status.json")
    return 0 if known else 1


if __name__ == "__main__":
    sys.exit(main())
