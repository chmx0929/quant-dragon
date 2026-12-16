#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""切换前归档工具。原 CLI 已停写。以下为旧版实现说明。

飞书「前向对照」页签：两个前向纸面账户（组名 train_net / stock_bull_7_28_56）。

★ 组名是**稳定标识**，不是档案名：`train_net` 这一组的含义是「现行档候选池」。
  档案会换（2026-12-08 起 train_net → p01_net），组名不变，否则历史归档全部对不上。
  标签里的档案名一律从 config 取，别再写死 —— 写死过一次，切换当天就变成了错口径。

数据源：
  · data/live/v7_shadow/accounts/<date>.json  两组的净值、收益、回撤、持仓、平仓统计
  · data/live/v7_shadow/signals/<date>.json   当日两组信号（candidate / eligible_count）
只读本地归档，不重算；按日期倒序（最新在上），每组一行。
"""
from __future__ import annotations
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from config import v7 as V7  # noqa: E402
from scripts import feishu_merged as fm  # noqa: E402

TAB = "前向对照"
DIR = ROOT / "data" / "live" / "v7_shadow"
COLS = ["日期", "组别", "账户净值", "累计收益%", "当日收益%", "最大回撤%",
        "已平仓/胜率", "当前持仓", "当日信号", "合格候选数"]
GROUPS = ("train_net", "stock_bull_7_28_56")
LABEL = {"train_net": f"现行档（{V7.RULE_PROFILE} · 现行候选池）",
         "stock_bull_7_28_56": f"现行档（{V7.RULE_PROFILE}）+ 个股7/28/56多头（入口已含均线多头，近似同组）"}


def _group_rows(day, acc, sig):
    out = []
    s = (sig.get("groups") or {})
    for g in GROUPS:
        ag = (acc.get("groups") or {}).get(g) or {}
        sg = s.get(g) or {}
        cand = sg.get("candidate")
        pos = ag.get("position")
        held = ""
        if isinstance(pos, dict) and pos.get("code"):
            held = f"{pos.get('name') or ''}({pos.get('code')}) 买入 {pos.get('entry_date') or pos.get('date')}"
        sig_txt = "空仓（无候选）"
        if isinstance(cand, dict) and cand.get("code"):
            sig_txt = f"{cand.get('name') or ''}({cand.get('code')})"
        win = ag.get("wins") or 0
        closed = ag.get("closed") or 0
        win_pct = (win / closed * 100) if closed else None
        out.append([
            day, LABEL.get(g, g),
            round(float(ag.get("nav") or 1.0), 4),
            round(float(ag.get("net_return_pct") or 0.0), 2),
            round(float(ag.get("day_return_pct") or 0.0), 2),
            round(float(ag.get("max_drawdown_pct") or 0.0), 2),
            f"{win}/{closed}" + (f"（{win_pct:.1f}%）" if win_pct is not None else ""),
            held or "空仓", sig_txt, sg.get("eligible_count", ""),
        ])
    return out


def main() -> int:
    print("旧版独立写表已停用。P01 已归档（2026-12-16），历史回放核验见 python -m online.p01.roles_sheet verify；A21337 使用 scripts/a21337.py。")
    return 2


def _legacy_main() -> int:
    acc_dir, sig_dir = DIR / "accounts", DIR / "signals"
    if not acc_dir.exists():
        print("尚无前向账户归档（先跑 scripts/v7_shadow_daily.py）", file=sys.stderr)
        return 2
    rows = [COLS]
    days = sorted((p.stem for p in acc_dir.glob("*.json")), reverse=True)[:30]
    for day in days:
        acc = json.loads((acc_dir / (day + ".json")).read_text(encoding="utf-8"))
        sigp = sig_dir / (day + ".json")
        sig = json.loads(sigp.read_text(encoding="utf-8")) if sigp.exists() else {}
        rows.extend(_group_rows(day, acc, sig))
    rows.append([""] * len(COLS))
    rows.append(["口径", "100 万元初始资金；两组同候选池，仅 stock_bull 组额外要求个股 MA7>MA28>MA56；"
                 "开盘价撮合、官方涨跌停/停牌约束、T+1、往返成本 0.36908%；不应用于实盘下单。"])
    token, tok = fm.cfg_token("p01")
    sid = fm.ensure_tab(token, tok, TAB, index=6)
    ok = fm.write(sid, token, tok, rows, ncol=len(COLS), nrow=400)
    print(f"{TAB}: {'ok' if ok else '失败'}（{len(days)} 个交易日 × 2 组）")
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
