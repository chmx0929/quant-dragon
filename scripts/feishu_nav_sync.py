#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""切换前归档工具。原 CLI 已停写。以下为旧版实现说明。

把「实盘已实现 + 回测基准净值」写到飞书「持仓监控」页签末尾（每日闭环）。

口径分离，绝不混算：
  · 实盘已实现：来自 data/live/v7_fills.jsonl（真实成交，逐笔累乘）；
  · 回测基准：reports/v7_base_latest.json（+ 次日开盘卖口径）；
  · 回测净值回撤：reports/v7_nav.json（仅用于冻结样本对照）。

★ 2026-12-06 修列错位：旧实现把净值行写在 K/L 列，而 K/L 已被
  「卖点状态 / 更新时间」占用 ⇒ 净值数字显示在「更新时间」下。
  现在净值块统一写在**持仓下方 A/B 列**：A=标签，B=数值；且保留持仓段。

运行时机：20:00 主选股末尾（写表之后）。幂等：先剔除旧「【净值】」行再写。
"""

from __future__ import annotations
import json, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.feishu_track_sheet import tenant_token  # noqa: E402
from scripts.feishu_projects import token as project_token  # noqa: E402

TAB = "持仓监控"
NCOL = 12


def live_realized() -> tuple[float, int]:
    from scripts.v7_fill import FILLS, _read, _round_trips
    from config import v7 as V7

    trades = [
        t
        for t in _round_trips(_read(FILLS))
        if str(t.get("entry_date") or "") >= V7.RULE_EFFECTIVE_DATE
    ]  # P01 起才计入实盘净值
    mult = 1.0
    for t in trades:
        mult *= 1 + t["ret_pct"] / 100
    return (mult - 1) * 100, len(trades)


def nav_rows_from_local(root=ROOT):
    """持仓页和净值任务共用同一份带日期校验的回测对照。"""
    live_ret, n_live = live_realized()
    bt = {}
    p = root / "reports" / "v7_base_latest.json"
    if p.exists():
        bt = json.loads(p.read_text(encoding="utf-8").replace("NaN", "null"))
    nav = {}
    pn = root / "reports" / "v7_nav.json"
    if pn.exists():
        nav = json.loads(pn.read_text(encoding="utf-8"))

    if (
        "net_cum" not in bt
        or "mdd_net_nav_pct" not in nav
        or "net_cum_pct" not in nav
        or not nav.get("end")
        or nav["end"] != (bt.get("meta") or {}).get("end")
    ):
        raise ValueError("回测与日净值缺失或截止日期不一致，跳过更新")
    return [
        ["—— 净值闭环（实盘 / 回测；与上方持仓无关，A/B 两列）", ""],
        ["口径", "数值"],
        [
            "【净值】实盘已平仓（成交价毛收益）",
            (f"{live_ret:+.2f}%（{n_live} 笔）" if n_live else "尚无 P01 平仓（0 笔）"),
        ],
        [
            "【净值】冻结研究（含事后成分）",
            f"已平仓净 {bt['net_cum']:+.2f}% / 含期末估值净 {nav['net_cum_pct']:+.2f}% / 成本后日回撤 {nav['mdd_net_nav_pct']:.2f}%",
        ],
    ]


def main() -> int:
    print("旧版独立写表已停用。P01 已归档（2026-12-16），历史回放核验见 python -m online.p01.roles_sheet verify；A21337 使用 scripts/a21337.py。")
    return 2


def _legacy_main() -> int:
    import time
    from scripts import feishu_merged as fm

    nav_rows = nav_rows_from_local()
    token, tok = project_token("p01"), tenant_token()
    sid = next(s["sheet_id"] for s in fm.list_tabs(token, tok) if s["title"] == TAB)
    # 保留持仓段。即使当前空仓，持仓同步也会写表头，缺失时不能推断为空仓。
    for attempt in range(2):
        if attempt:
            time.sleep(0.5)
        rows = [r for r in fm.read(sid, token, tok, ncol=NCOL) if r]
        if any(str(r[0]).strip() == "代码" for r in rows):
            break
    else:
        print("未读到持仓表头，拒绝覆盖", file=sys.stderr)
        return 2
    rows = [
        r
        for r in rows
        if not str(r[0]).startswith(("【净值】", "—— 净值闭环"))
        and str(r[0]).strip() != "口径"
    ]
    while rows and not any(str(x).strip() for x in rows[-1]):
        rows.pop()
    rows += [[""] * NCOL, *nav_rows]
    ok = fm.write(sid, token, tok, rows, ncol=NCOL, nrow=400)
    print("净值闭环", "ok" if ok else "失败", nav_rows[-2][1], nav_rows[-1][1])
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
