#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""飞书「策略实验清单」页签：列出已测试的买卖点/参数/风控策略，标出当前应用（✅）。

数据源：docs/STRATEGY_LIBRARY.json（唯一事实源，便于审阅/版本化）。
对应仓库文档：docs/STRATEGY_LIBRARY.md（由 scripts/gen_strategy_library_doc.py 生成）。
口径：
  · ✅ = 现行 P01（p01_net）实际生效的规则/组件；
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


def main() -> int:
    data = json.loads((ROOT / "docs" / "STRATEGY_LIBRARY.json").read_text(encoding="utf-8"))
    header = data.get("header") or COLS
    rows = data.get("rows") or []
    note = ["说明", "✅=现行 P01 实际生效；—=已测试未采用/已回退；「历史」=曾用或研究对照，非现行参数。",
            "数字为各自测试口径，不可混引；以对应文档为准。"]
    out = [header, note] + [list(r) for r in rows]
    token, tok = fm.cfg_token("p01")
    sid = fm.ensure_tab(token, tok, TAB, index=7)
    ok = fm.write(sid, token, tok, out, ncol=len(header), nrow=400)
    print(f"{TAB}: {'ok' if ok else '失败'}（{len(rows)} 条策略/实验）")
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
