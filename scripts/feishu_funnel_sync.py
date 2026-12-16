#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""切换前归档工具。原 CLI 已停写。以下为旧版实现说明。

把选股漏斗写入飞书「选股漏斗」页签（最新基准日在上）。

列：基准日 | 层级 | 规则 | 剩余 | 本层剔除（≤9 只时列出，附所属板块）

★ 2026-12-09 纠错：原实现把 pick_v7 的 `codes`（本层剔除名单）当「剩余个股」，
  导致已上穿 MA7 的股票被标在「上穿 MA7」行；现明确列「本层剔除」，不再误标。
  最终存活另起汇总行。
"""

from __future__ import annotations
import json, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.feishu_track_sheet import tenant_token  # noqa: E402
from scripts.feishu_projects import token as project_token  # noqa: E402

TAB = "选股漏斗"
SHOW_WHEN_CUT_LE = 9  # 本层剔除 ≤ 9 只时列出明细（避免误把剔除当剩余）
COLS = ["基准日", "层级", "规则", "剩余", "本层剔除（≤9 只时列出，含板块）"]


def _fmt(codes) -> str:
    """兼容字符串/dict两种survivors格式，输出名称(代码)·行业。"""
    out = []
    for c in codes:
        if isinstance(c, dict):
            code = str(c.get("code") or "")
            label = str(c.get("name") or code)
            sec = str(c.get("sector") or "")
            out.append(f"{label}({code})·{sec}" if sec else f"{label}({code})")
            continue
        out.append(str(c))
    return "；".join(out)


def main() -> int:
    print("旧版独立写表已停用。P01 已归档（2026-12-16），历史回放核验见 python -m online.p01.roles_sheet verify；A21337 使用 scripts/a21337.py。")
    return 2


def _legacy_main() -> int:
    fp = ROOT / "reports" / "funnel_v7.json"
    if not fp.exists():
        print("缺 reports/funnel_v7.json，先跑 funnel_v7.py", file=sys.stderr)
        return 2
    d = json.loads(fp.read_text(encoding="utf-8"))
    layers = d.get("layers") or []
    pick = ROOT / "reports" / "pick_v7.json"
    plan = json.loads(pick.read_text(encoding="utf-8")) if pick.exists() else {}
    if not d.get("date") or plan.get("date") != d["date"]:
        print("漏斗与最新选股日期不符，拒绝覆盖", file=sys.stderr)
        return 2
    if "all_candidates" in plan and {r["code"] for r in plan["all_candidates"]} != {
        r["code"] for r in d["survivors"]
    }:
        print("存活名单与最新计划不符，拒绝覆盖", file=sys.stderr)
        return 2
    date = str(d["date"])
    rows = [COLS]
    prev_name = ""
    for L in layers:
        left = L.get("left") or 0
        cut = L.get("cut") or 0
        name = str(L.get("name", ""))
        cells = ""
        if 0 < cut <= SHOW_WHEN_CUT_LE:
            cells = _fmt((L.get("cut_codes") or [])[:cut])
        rows.append(
            [
                date if name != prev_name else "",
                str(L.get("level") or ""),
                name,
                str(left),
                cells,
            ]
        )
        prev_name = name
    # 末行：最终存活（始终列出，没有就写 0 只）
    if d.get("mode") == "gate_blocked":
        rows.append(
            [
                date,
                "大盘",
                "市场门未通过",
                "",
                f"未评估 {d['unevaluated']} 只，未做完整逐票筛选",
            ]
        )
    surv = d.get("survivors") or []
    rows.append(
        [
            "",
            "汇总",
            "★ 最终存活（候选）",
            str(len(surv)),
            (_fmt(surv) if surv else "0 只（今日无候选）"),
        ]
    )
    import config.v7 as V7

    _eff = V7.RULE_EFFECTIVE_DATE
    _mode = "生效前回放（现行参数，仅供对照）" if date < _eff else "现行档案实盘口径"
    rows.append([""] * 4)
    rows.append(
        [
            "口径",
            "",
            f"档案 {V7.RULE_PROFILE}｜涨停≥{V7.MIN_LIMIT_UP}｜板块5日{'关闭' if V7.MIN_SEC_RET5 <= -90 else f'≥{V7.MIN_SEC_RET5:g}%'}｜"
            f"成交额≥{V7.MIN_AMT / 1e8:g}亿｜涨幅>{V7.PCT_B:g}%｜情绪≥{V7.SENT_BUY_MIN}",
            "",
            "",
        ]
    )
    rows.append(
        [
            "说明",
            "",
            f"基准日 {date}：{_mode}；生效日 {_eff}（自该日收盘信号起为实盘口径）",
            "",
            "",
        ]
    )
    rows.append(
        [
            "说明",
            "",
            "「本层剔除」为当前层被剔除；上市<60交易日/ST/科创/创业/北交已先在股票池层统一过滤；最终存活以汇总行为准",
            "",
            "",
        ]
    )
    from scripts import feishu_merged as fm

    token, tok = project_token("p01"), tenant_token()
    sid = fm.ensure_tab(token, tok, TAB, index=2)
    ok = fm.write(sid, token, tok, rows, ncol=22, nrow=200)
    print(
        f"{TAB}: {'ok' if ok else '失败'}（{len(rows) - 1} 行，基准日 {date}）",
        file=sys.stderr,
    )
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
