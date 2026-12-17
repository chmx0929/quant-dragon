#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从 docs/STRATEGY_LIBRARY.json 生成 docs/STRATEGY_LIBRARY.md。

用法：
  python scripts/gen_strategy_library_doc.py          # 重新生成
  python scripts/gen_strategy_library_doc.py --check  # 只校验是否最新

单一事实源：docs/STRATEGY_LIBRARY.json（飞书「策略实验清单」也读它）。
"""
from __future__ import annotations
import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "docs" / "STRATEGY_LIBRARY.json"
OUT = ROOT / "docs" / "STRATEGY_LIBRARY.md"

def render() -> str:
    data = json.loads(SRC.read_text(encoding="utf-8"))
    header = data.get("header") or []
    rows = data.get("rows") or []
    applied = sum(1 for r in rows if len(r) > 7 and "✅" in str(r[7]))
    lines = [
        "# 实验策略清单（P01 研究归档）",
        "",
        "> 由 docs/STRATEGY_LIBRARY.json 自动生成，请勿手改；飞书「策略实验清单」旧页签已随 P01 归档，当前 A21337 工作簿无此页签。",
        "> 生成器：scripts/gen_strategy_library_doc.py。",
        ">",
        "> 标记：✅=P01 历史采用规则（P01 已于 2026-12-16 归档，当前 A21337 同群限价版见 docs/A21337_STRATEGY.md）；—=已测试未采用/已回退；历史=曾用或研究对照，非现行参数。",
        f"> 条目：{len(rows)} 条；其中 ✅ 本地采用 {applied} 条。",
        "",
        "| " + " | ".join(header) + " |",
        "|" + "|".join("---" for _ in header) + "|",
    ]
    for r in rows:
        cells = [str(x).replace("|", "\\|").replace("\n", " ") for x in r]
        lines.append("| " + " | ".join(cells) + " |")
    lines += ["", "> 仅为量化研究参考，不构成投资建议。", ""]
    return "\n".join(lines)

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()
    body = render()
    if a.check:
        old = OUT.read_text(encoding="utf-8") if OUT.exists() else ""
        if old != body:
            print(f"[FAIL] {OUT} 不是最新，请运行 scripts/gen_strategy_library_doc.py")
            return 1
        print(f"[OK] {OUT.name} 与 JSON 一致")
        return 0
    OUT.write_text(body, encoding="utf-8")
    print(f"[策略库] -> {OUT}（{len(body.splitlines())} 行）")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
