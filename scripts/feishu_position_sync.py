#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""同步 v7 持仓到飞书「持仓监控」页签：现价、盈亏、持有天数、卖点状态、更新时间。

★ 2026-12-06 修两处：
  1. 卖点状态取自**收盘权威**产物 reports/exit_v7.json（六条卖点 + T+1），
     不再用已停用的盘中巡检 sell_v7.json；
  2. 更新时间 = 该状态对应的判定时间（exit_v7.generated_at），不是行情时间；
  3. 净值块（实盘/回测）由 feishu_nav_sync 写在**持仓下方 A/B 列**，本脚本写持仓时**保留**该块，
     避免「净值数字落到 卖点状态/更新时间 列」的旧列错位问题。
"""
from __future__ import annotations
import argparse, json, sys, time, urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from scripts.feishu_track_sheet import tenant_token  # noqa: E402
from datahub.realtime import fetch_quotes  # noqa: E402

TAB = "持仓监控"
NCOL = 12
HEAD = ["代码", "名称", "买入日", "买入价", "现价", "涨跌%", "持仓天数", "股数", "市值(元)", "盈亏(元)",
        "卖点状态", "更新时间"]


def api(method, url, tok, body=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", "Bearer " + tok)
    req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())


def _exit_map() -> tuple[dict, str]:
    p = ROOT / "reports" / "exit_v7.json"
    if not p.exists():
        return {}, ""
    d = json.loads(p.read_text(encoding="utf-8").replace("NaN", "null"))
    gen = str(d.get("generated_at") or "")
    upd = ""
    if gen:
        try:
            upd = datetime.fromisoformat(gen).strftime("%Y-%m-%d %H:%M")
        except ValueError:
            upd = gen[:16].replace("T", " ")
    return {(r["code"], str(r["entry_date"])): r for r in (d.get("positions") or [])
            if r.get("entry_date") and r.get("code")}, upd


def status_of(rec: dict | None) -> str:
    if not rec:
        return "该持仓批次尚无收盘卖点判定"
    action = str(rec.get("action") or "hold")
    reasons = [str(x) for x in (rec.get("reasons") or [])]
    if action == "sell":
        return "卖出：" + ("/".join(reasons) if reasons else "触发规则")
    if action == "nodata":
        return "无当日行情（停牌/缺数据）"
    return "持有（未触发）" if not reasons else "持有：" + "/".join(reasons)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--positions", default=str(ROOT / "data" / "live" / "v7_positions.json"))
    a = ap.parse_args()
    cfg = json.loads((ROOT / "config" / "feishu_sheet.json").read_text(encoding="utf-8"))
    token, tok = cfg["spreadsheet_token"], tenant_token()
    base = "https://open.feishu.cn/open-apis/sheets/v3/spreadsheets/" + token
    meta = api("GET", base + "/sheets/query", tok)
    tab = next((s for s in (meta.get("data") or {}).get("sheets") or [] if s.get("title") == TAB), None)
    if tab is None:
        api("POST", "https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/" + token + "/sheets_batch_update",
            tok, {"requests": [{"addSheet": {"properties": {"title": TAB, "index": 1}}}]})
        meta = api("GET", base + "/sheets/query", tok)
        tab = next(s for s in (meta.get("data") or {}).get("sheets") or [] if s.get("title") == TAB)
    sid = tab["sheet_id"]
    vals = "https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/" + token + "/values"

    rng = api("GET", vals + "/" + sid + "!A1:L400", tok)
    cur = [[("" if c is None else str(c)) for c in (r + [""] * NCOL)[:NCOL]]
           for r in rng["data"]["valueRange"]["values"]]
    nav_rows = [r for r in cur if str(r[0]).startswith("【净值】")]
    if not nav_rows:
        # ★ 2026-12-07：PUT→GET 偶发读旧版（净值块刚写完却读不到）⇒ 重读；仍为空则本地重建，绝不清空
        time.sleep(0.5)
        rng = api("GET", vals + "/" + sid + "!A1:L400", tok)
        cur = [[("" if c is None else str(c)) for c in (r + [""] * NCOL)[:NCOL]]
               for r in rng["data"]["valueRange"]["values"]]
        nav_rows = [r for r in cur if str(r[0]).startswith("【净值】")]
    if not nav_rows:
        nav_rows = _nav_rows_from_local()

    pos = []
    pp = Path(a.positions)
    if pp.exists():
        pos = json.loads(pp.read_text(encoding="utf-8")).get("positions", [])
    pos = sorted(pos, key=lambda x: str(x.get("entry_date", "")), reverse=True)
    ex, upd0 = _exit_map()
    codes = [p["code"] for p in pos]
    q = {}
    if codes:
        try:
            q, _ = fetch_quotes(codes)
        except Exception:  # noqa: BLE001
            q = {}
    rows = [HEAD]
    for p in pos:
        c = p["code"]
        v = q.get(c) or {}
        d0 = str(p.get("entry_date") or p.get("date") or "")
        rec = ex.get((c, d0)) or {}
        price = float(v.get("price") or rec.get("close") or 0)
        entry = float(p.get("entry") or p.get("entry_px") or 0)
        pct = (price / entry - 1) * 100 if price and entry else None
        shares = int(p.get("shares") or 0)
        mv = price * shares if price else 0
        pnl = (price - entry) * shares if price and entry else 0
        days = None
        if len(d0) == 8:
            try:
                days = (datetime.now() - datetime.strptime(d0, "%Y%m%d")).days
            except ValueError:
                days = None
        rows.append([c, p.get("name", ""), d0, entry, price or "",
                     round(pct, 2) if pct is not None else "",
                     days if days is not None else "", shares,
                     round(mv, 0) if mv else "", round(pnl, 0) if pnl else "",
                     status_of(rec), upd0 if rec else ""])
    out_rows = rows + [[""] * NCOL]
    for nr in nav_rows:
        out_rows.append(nr)
    api("PUT", vals, tok, {"valueRange": {"range": f"{sid}!A1:L400",
                                         "values": [[""] * NCOL for _ in range(400)]}})
    r = api("PUT", vals, tok, {"valueRange": {"range": f"{sid}!A1:L{len(out_rows)}", "values": out_rows}})
    print(f"{TAB}: {'ok' if r.get('code') == 0 else '失败'}（{len(pos)} 只持仓，净值行 {len(nav_rows)}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
