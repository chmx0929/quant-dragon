#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 v7 策略口径与每日信号写入飞书表格页签（策略说明 / 每日信号）。幂等。"""
from __future__ import annotations
import json, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from scripts import feishu_merged as fm
from scripts.feishu_track_sheet import tenant_token  # noqa: E402

TAB_SPEC = "策略说明"
TAB_SIG = "每日信号"
from engine.v7_feishu_rows import rows as _feishu_rows
from scripts.feishu_projects import token as project_token  # noqa: E402

ROWS_SPEC = _feishu_rows()


def strategy_rows() -> list:
    """策略说明（合并策略分层后）：通用口径 + 各层买卖点 + 执行风控。"""
    from engine import v7_layers
    rows = [list(r) for r in ROWS_SPEC if r]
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

def main() -> int:
    token = project_token("p01")
    tok = tenant_token()
    sid = fm.ensure_tab(token, tok, TAB_SPEC, index=3)
    if not sid:
        print("页签创建失败", file=sys.stderr)
        return 2
    rows = strategy_rows()
    ok = fm.write(sid, token, tok, rows, ncol=22, nrow=200)
    print("策略页签写入:", "ok" if ok else "失败", f"({len(rows)} 行)")
    # 每日信号与运行日志分表。
    ok2 = True
    p = ROOT / "data" / "live" / "paper_v7.json"
    if p.exists():
        recs = json.loads(p.read_text(encoding="utf-8")).get("records", [])
        sig = [["基准日", "市场", "股票名称", "代码", "买点", "涨幅%", "成交额(亿)", "行业",
                "板块ETF", "所属概念", "放弃开盘价(≥此价不买)", "开盘计划"]]
        recs = sorted(recs, key=lambda x: str(x.get("date", "")), reverse=True)
        for r in recs[:120]:
            cs = r.get("candidates", [])
            mode = (r.get("entry_plan") or {}).get("mode")
            plan = {"kill_switch": "已停机，仅观察", "full": "持仓中，仅观察", "unverified": "仓位待核对，仅观察",
                    "rotate": "旧仓卖成后同开盘换仓", "buy": "可新开仓"}.get(mode, "历史候选")
            if not cs:
                sig.append([r.get("date"), r.get("market"), "无新增候选", "", "", "", "", "", "", "", "", plan if mode != "buy" else "无新增候选"])
                continue
            for c in cs[:1]:
                sig.append([r.get("date"), r.get("market"), c.get("name", c.get("code")), c.get("code"),
                            c.get("type"), c.get("pct"), c.get("amt_yi"), c.get("sector", ""),
                            (c.get("sector_etf") or "") + (f"（{c.get('sector_etf_code')}）" if c.get("sector_etf_code") else ""),
                            "、".join(c.get("concepts") or []), c.get("abort_open_above", ""), plan])
        sid2 = fm.ensure_tab(token, tok, TAB_SIG, index=0)
        ok2 = fm.write(sid2, token, tok, sig, ncol=12, nrow=400)
        print("每日信号页签写入:", "ok" if ok2 else "失败", f"({len(sig)-1} 条)")
    print("https://my.feishu.cn/sheets/" + token)
    return 0 if ok and ok2 else 2


if __name__ == "__main__":
    raise SystemExit(main())
