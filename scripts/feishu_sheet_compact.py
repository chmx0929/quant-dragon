#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""飞书表格合并迁移（2026-12-06）：

  · 策略说明 ← 策略说明 + 策略分层（一个页签：通用口径 + 各层买卖点表 + 执行风控）
  · 每日信号与运行日志 ← 每日信号 + 运行日志（一个页签：上段运行日志、下段每日信号）
  · 删除：盘中监控、盘中卖点、策略分层、每日信号、运行日志（旧）
  · 保留：选股漏斗、持仓监控（净值仍写在持仓监控末尾）
"""
from __future__ import annotations
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from scripts import feishu_merged as fm  # noqa: E402
from scripts.feishu_v7_record import ROWS_SPEC, strategy_rows  # noqa: E402
from engine import v7_layers  # noqa: E402

TAB_STRATEGY = "策略说明"
TAB_MERGED = "每日信号与运行日志"
TAB_FUNNEL = "选股漏斗"
TAB_POS = "持仓监控"


def strategy_rows():
    rows = [["项目", "口径", "备注"]]
    general = [r for r in ROWS_SPEC[1:] if r and r[0] not in ("策略分层", "盘中监控表")]
    rows += general
    rows.append([])
    rows.append(["各层买卖点（参数取 config/v7.py，与回测/实盘同源）"])
    rows.append(["层级", "买点", "卖点", "买点依据", "卖点依据"])
    for r in v7_layers._layers():
        rows.append([r["layer"], r["buy"], r["sell"], r["buy_why"], r["sell_why"]])
    rows.append([])
    rows.append(["执行与风控（跨层）", "规则", "依据"])
    for e in v7_layers.execution_rows():
        rows.append([e["item"], e["rule"], e["why"]])
    return rows


def signal_rows():
    """从 paper_v7 记录构造每日信号表（与旧「每日信号」同口径）。"""
    import json
    p = ROOT / "data" / "live" / "paper_v7.json"
    head = [["基准日", "市场", "股票名称", "代码", "买点", "涨幅%", "成交额(亿)", "行业",
             "板块ETF", "所属概念", "放弃开盘价(≥此价不买)"]]
    if not p.exists():
        return head
    recs = json.loads(p.read_text(encoding="utf-8")).get("records", [])
    recs = sorted(recs, key=lambda x: str(x.get("date", "")), reverse=True)
    rows = list(head)
    for r in recs[:120]:
        cs = r.get("candidates", [])
        if not cs:
            rows.append([r.get("date"), r.get("market"), "空仓", "", "", "", "", "", "", "", ""])
            continue
        for c in cs[:1]:
            rows.append([r.get("date"), r.get("market"), c.get("name", c.get("code")), c.get("code"),
                         c.get("type"), c.get("pct"), c.get("amt_yi"), c.get("sector", ""),
                         (c.get("sector_etf") or "") + (f"（{c.get('sector_etf_code')}）" if c.get("sector_etf_code") else ""),
                         "、".join(c.get("concepts") or []), c.get("abort_open_above", "")])
    return rows


def main() -> int:
    token, tok = fm.cfg_token()
    print("[compact] tabs:", [s.get("title") for s in fm.list_tabs(token, tok)])
    # 1) 旧运行日志（迁移源）
    logs = []
    for s in fm.list_tabs(token, tok):
        if s.get("title") == "运行日志":
            sid = s.get("sheet_id") or s.get("sheetId")
            rows = fm.read(sid, token, tok)
            if rows and rows[0] and str(rows[0][0]).strip() == "时间":
                logs = [r for r in rows[1:] if r and any(str(x).strip() for x in r)]
            break
    print("[compact] 迁移日志", len(logs), "条")
    # 2) 策略说明（合并）
    sid_s = fm.ensure_tab(token, tok, TAB_STRATEGY, index=0)
    ok1 = fm.write(sid_s, token, tok, strategy_rows())
    print("[compact] 策略说明:", "ok" if ok1 else "失败", "行数", len(strategy_rows()))
    # 3) 每日信号与运行日志（合并）
    sid_m = fm.ensure_tab(token, tok, TAB_MERGED, index=1)
    sig = signal_rows()
    ok2 = fm.write(sid_m, token, tok, fm.compose(logs, sig))
    print("[compact] 每日信号与运行日志:", "ok" if ok2 else "失败", "日志", len(logs), "信号", len(sig))
    # 4) 删除旧页签
    for tab in ("盘中监控", "盘中卖点", "策略分层", "每日信号", "运行日志"):
        if tab in (TAB_STRATEGY, TAB_MERGED):
            continue
        print("[compact] 删除页签", tab, ":", fm.delete_tab(token, tok, tab))
    print("[compact] 剩余页签:", [s.get("title") for s in fm.list_tabs(token, tok)])
    return 0 if ok1 and ok2 else 3


if __name__ == "__main__":
    raise SystemExit(main())