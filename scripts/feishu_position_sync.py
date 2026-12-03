#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""同步 v7 持仓到飞书「持仓监控」页签：现价、盈亏、持有天数、卖点状态。"""
from __future__ import annotations
import json, pickle, sys, urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from scripts.feishu_track_sheet import tenant_token  # noqa: E402
from datahub.realtime import fetch_quotes  # noqa: E402

TAB = "持仓监控"
POS = ROOT / "data" / "live" / "v7_positions.json"
SELL = ROOT / "reports" / "sell_v7.json"


def api(method, url, tok, body=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", "Bearer " + tok)
    req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())


def main() -> int:
    cfg = json.loads((ROOT / "config" / "feishu_sheet.json").read_text(encoding="utf-8"))
    token, tok = cfg["spreadsheet_token"], tenant_token()
    base = "https://open.feishu.cn/open-apis/sheets/v3/spreadsheets/" + token
    meta = api("GET", base + "/sheets/query", tok)
    sheets = (meta.get("data") or {}).get("sheets") or []
    tab = next((s for s in sheets if s.get("title") == TAB), None)
    if tab is None:
        api("POST", "https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/" + token + "/sheets_batch_update",
            tok, {"requests": [{"addSheet": {"properties": {"title": TAB, "index": 1}}}]})
        meta = api("GET", base + "/sheets/query", tok)
        sheets = (meta.get("data") or {}).get("sheets") or []
        tab = next(s for s in sheets if s.get("title") == TAB)
    sid = tab["sheet_id"]

    pos = []
    if POS.exists():
        pos = json.loads(POS.read_text(encoding="utf-8")).get("positions", [])
    sells = {}
    if SELL.exists():
        try:
            for s in json.loads(SELL.read_text(encoding="utf-8")).get("sells", []):
                sells[s["code"]] = s
        except Exception:  # noqa: BLE001
            sells = {}
    codes = [p["code"] for p in pos]
    q = {}
    if codes:
        q, _ = fetch_quotes(codes)
    pos = sorted(pos, key=lambda x: str(x.get("entry_date", "")), reverse=True)
    rows = [["代码", "名称", "买入日", "买入价", "现价", "涨跌%", "持仓天数", "股数", "市值(元)", "盈亏(元)", "卖点状态", "更新时间"]]
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    for p in pos:
        c = p["code"]
        v = q.get(c) or {}
        price = float(v.get("price") or 0)
        entry = float(p.get("entry") or 0)
        pct = (price/entry - 1) * 100 if price and entry else None
        shares = int(p.get("shares") or 0)
        mv = price * shares if price else 0
        pnl = (price - entry) * shares if price and entry else 0
        d0 = str(p.get("entry_date") or "")
        days = None
        if len(d0) == 8:
            try:
                days = (datetime.now() - datetime.strptime(d0, "%Y%m%d")).days
            except ValueError:
                days = None
        s = sells.get(c)
        status = "触发卖点：" + "/".join(s["reasons"]) if s else "持有（未触发）"
        rows.append([c, p.get("name", ""), p.get("entry_date", ""), entry, price or "",
                     round(pct, 2) if pct is not None else "", days if days is not None else "",
                     shares, round(mv, 0) if mv else "", round(pnl, 0) if pnl else "", status, now])
    url = "https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/" + token + "/values"
    api("PUT", url, tok, {"valueRange": {"range": f"{sid}!A1:L100", "values": [[""] * 12 for _ in range(100)]}})
    r = api("PUT", url, tok, {"valueRange": {"range": f"{sid}!A1:L{len(rows)}", "values": rows}})
    print(f"{TAB}: {'ok' if r.get('code') == 0 else '失败'}（{len(rows)-1} 只持仓）")
    for row in rows[1:]:
        print(" ", row[1], row[0], "成本", row[3], "现价", row[4], "盈亏%", row[5], "|", row[10])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
