#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""飞书「策略实验清单」历史页签（P01 已归档，仅历史回放；新 A21337 工作簿无此页签）：列出已测试的买卖点/参数/风控策略。

数据源：docs/STRATEGY_LIBRARY.json（唯一事实源，便于审阅/版本化）。
对应仓库文档：docs/STRATEGY_LIBRARY.md（由 scripts/gen_strategy_library_doc.py 生成）。
口径：
  · ✅ = P01 历史采用的规则/组件（P01 已归档）；
  · — = 已测试但未采用或已回退；
  · 「历史」= 曾使用/研究对照，不代表当前参数。
本页只做归档展示，不参与选股/卖点计算。
"""
from __future__ import annotations
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from scripts import feishu_merged as fm  # noqa: E402

TAB = "策略实验清单"
COLS = ["编号", "类别", "策略/实验", "核心规则/参数", "测试口径", "结果/证据", "结论", "是否应用", "备注/文档"]


def library_rows() -> list[list]:
    data = json.loads((ROOT / "docs" / "STRATEGY_LIBRARY.json").read_text(encoding="utf-8"))
    header = data.get("header") or COLS
    rows = data.get("rows") or []
    note = ["说明", "✅ 为本地 P01 角色方案采用的规则，外部运行状态另查 Harness。「历史」仅作追溯，— 为未采用或已回退。",
            "数字为各自测试口径，不可混引；以对应文档为准。"]
    return [header, note] + [list(r) for r in rows]


def main() -> int:
    out = library_rows()
    token, tok = fm.cfg_token("p01")
    sid = fm.ensure_tab(token, tok, TAB, index=7)
    ok = fm.write(sid, token, tok, out, ncol=len(out[0]), nrow=len(out))
    print(f"{TAB}: {'ok' if ok else '失败'}（{len(out) - 2} 条策略/实验）")
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
