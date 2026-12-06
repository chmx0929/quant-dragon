#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 14:45 盘中卖点扫描结果写入飞书「盘中卖点」页签（幂等）。

★ 2026-12-06：对应定时任务已删除，页签保留历史记录。"""
from __future__ import annotations
import json, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from scripts.feishu_track_sheet import tenant_token, _api  # noqa: E402

TOKEN = "YrmNs345mhKgCHtzqoscIBFDnzc"
TAB = "盘中卖点"
BASE = "https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/" + TOKEN
SRC = ROOT / "reports" / "sell_v7_1445.json"


def ensure_tab(tok):
    st, res = _api(BASE + "/metainfo", token=tok)
    for s in (((res.get("data") or {}).get("sheets")) or []):
        if s.get("title") == TAB:
            return s.get("sheet_id") or s.get("sheetId")
    st, res = _api(BASE + "/sheets_batch_update", {"requests": [{"addSheet": {"properties": {
        "title": TAB, "grid_properties": {"row_count": 200, "column_count": 10}}}}]}, token=tok)
    if res.get("code") != 0:
        raise SystemExit(f"建页签失败: {res}")
    st, res = _api(BASE + "/metainfo", token=tok)
    for s in (((res.get("data") or {}).get("sheets")) or []):
        if s.get("title") == TAB:
            return s.get("sheet_id") or s.get("sheetId")
    raise SystemExit("页签已建但未找到")


def main() -> int:
    tok = tenant_token()
    if not tok:
        print("[sell-sync] 无 token", file=sys.stderr); return 2
    sid = ensure_tab(tok)
    d = json.loads(SRC.read_text(encoding="utf-8")) if SRC.exists() else {}
    values = [["时间", "代码", "名称", "板块", "触发规则", "现价", "涨幅%", "动作", "备注"],
              ["说明", "", "", "", "14:45 盘中卖点任务已于 2026-12-06 删除（回测不提升：994.6 vs 1047.8，−53pp）", "", "", "", "保留页签仅作历史记录"]]
    if not d:
        values.append(["—", "—", "—", "—", "无扫描结果", "", "", "", "先运行 scripts/intraday_sell_1445.py"])
    else:
        ts = f"{d.get('date','')} {d.get('time','')}"
        poss = d.get("positions") or []
        if not poss:
            values.append([ts, "—", "—", "—", d.get("note") or "无持仓", "", "", "空仓", "大盘卖点仍按收盘判定"])
        for r in poss:
            rules = "；".join(r.get("rules") or []) or "无"
            values.append([ts, r.get("code"), r.get("name"), r.get("sector") or "",
                           rules, r.get("price"), r.get("pct"),
                           ("建议14:45卖出" if r.get("action") == "sell_1445" else "持有"),
                           (d.get("excluded_rule") or "")])
    n = max(len(values), 60)
    rows = values + [[''] * 9 for _ in range(n - len(values))]
    st, res = _api(BASE + "/values_batch_update",
                   {"valueRanges": [{"range": sid + "!A1:I" + str(n), "values": rows}]}, token=tok)
    ok = res.get("code") == 0
    print("[sell-sync]", "ok" if ok else json.dumps(res, ensure_ascii=False)[:300])
    return 0 if ok else 3


if __name__ == "__main__":
    raise SystemExit(main())