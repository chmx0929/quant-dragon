#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""整理飞书表格（历史工具，已由 feishu_sheet_rebuild.py 取代）。

保留仅用于一次性改名；日常重建用 feishu_sheet_rebuild.py。
"""
from __future__ import annotations
import json, sys, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from scripts.feishu_track_sheet import tenant_token  # noqa: E402


def api(method, url, tok, body=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", "Bearer " + tok)
    req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())


def main() -> int:
    cfg = json.loads((ROOT / "config" / "feishu_sheet.json").read_text(encoding="utf-8"))
    t = cfg["spreadsheet_token"]
    tok = tenant_token()
    base = "https://open.feishu.cn/open-apis/sheets/v3/spreadsheets/" + t
    meta = api("GET", base + "/sheets/query", tok)
    sheets = (meta.get("data") or {}).get("sheets") or []
    by_title = {s["title"]: s["sheet_id"] for s in sheets}
    by_id = {s["sheet_id"]: s["title"] for s in sheets}
    print("现有页签:", list(by_title))

    # 1) 删除废弃页签
    for dead in ("实盘启动",):
        if dead in by_title:
            api("POST", "https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/" + t + "/sheets_batch_update",
                tok, {"requests": [{"deleteSheet": {"sheetId": by_title[dead]}}]})
            print("已删除页签:", dead)

    # 2) 重命名
    renames = [("v7策略", "策略说明"), ("v7信号", "每日信号"), ("Sheet1", "旧系统台账")]
    reqs = []
    for old, new in renames:
        if old in by_title and new not in by_title:
            reqs.append({"updateSheet": {"properties": {"sheetId": by_title[old], "title": new}}})
    if reqs:
        r = api("POST", "https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/" + t + "/sheets_batch_update",
                tok, {"requests": reqs})
        print("重命名:", "ok" if r.get("code") == 0 else r)

    # 3) 精简「每日信号」列
    meta = api("GET", base + "/sheets/query", tok)
    sheets = (meta.get("data") or {}).get("sheets") or []
    sig = next((s for s in sheets if s["title"] == "每日信号"), None)
    if sig:
        sid = sig["sheet_id"]
        recs = []
        p = ROOT / "data" / "live" / "paper_v7.json"
        if p.exists():
            recs = json.loads(p.read_text(encoding="utf-8")).get("records", [])
        rows = [["基准日", "市场", "股票名称", "代码", "打法", "涨幅%", "成交额(亿)", "行业", "行业ETF", "所属概念"]]
        for r in recs[-120:]:
            cs = r.get("candidates", [])
            if not cs:
                rows.append([r.get("date"), r.get("market"), "空仓", "", "", "", "", "", "", ""])
                continue
            for c in cs:
                rows.append([r.get("date"), r.get("market"), c.get("name", ""), c.get("code", ""),
                             c.get("type", ""), c.get("pct", ""), c.get("amt_yi", ""),
                             c.get("sector", ""),
                             (c.get("sector_etf") or "") + (f"（{c.get('sector_etf_code')}）" if c.get("sector_etf_code") else ""),
                             "、".join(c.get("concepts") or [])])
        url = "https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/" + t + "/values"
        # 先清空旧内容（写到 200 行，覆盖历史残留）
        api("PUT", url, tok, {"valueRange": {"range": f"{sid}!A1:J200",
                                            "values": [[""] * 10 for _ in range(200)]}})
        r = api("PUT", url, tok, {"valueRange": {"range": f"{sid}!A1:J{len(rows)}", "values": rows}})
        print("每日信号写入:", "ok" if r.get("code") == 0 else r, f"({len(rows)-1} 行)")

    meta = api("GET", base + "/sheets/query", tok)
    print("最终页签:", [s["title"] for s in (meta.get("data") or {}).get("sheets") or []])
    print("https://my.feishu.cn/sheets/" + t)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
