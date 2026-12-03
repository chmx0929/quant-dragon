#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 9:25 竞价确认结果回填到飞书「每日信号」对应行（K/L 列）。"""
from __future__ import annotations
import json, sys, urllib.request
from pathlib import Path

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
from scripts.feishu_track_sheet import tenant_token  # noqa: E402

TAB = "每日信号"


def api(method, url, tok, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", "Bearer " + tok)
    req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())


def main() -> int:
    ac = ROOT / "reports" / "auction_check.json"
    if not ac.exists():
        print("缺 reports/auction_check.json", file=sys.stderr)
        return 2
    a = json.loads(ac.read_text(encoding="utf-8"))
    if not a.get("code"):
        print("无候选，跳过竞价回填")
        return 0
    base_date = ""
    pk = ROOT / "reports" / "pick_v7.json"
    if pk.exists():
        base_date = str(json.loads(pk.read_text(encoding="utf-8")).get("date") or "")
    cfg = json.loads((ROOT / "config" / "feishu_sheet.json").read_text(encoding="utf-8"))
    token, tok = cfg["spreadsheet_token"], tenant_token()
    b = "https://open.feishu.cn/open-apis/sheets/v3/spreadsheets/" + token
    m = api("GET", b + "/sheets/query", tok)
    sid = [s["sheet_id"] for s in (m.get("data") or {}).get("sheets") or [] if s["title"] == TAB][0]
    url = "https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/" + token + "/values/" + sid + "!A1:L200"
    v = api("GET", url, tok)
    rows = (((v.get("data") or {}).get("valueRange")) or {}).get("values") or []
    target_row = 0
    for i, r in enumerate(rows[1:], start=2):
        if base_date and str(r[0]).strip() == base_date:
            target_row = i
            break
    if not target_row:
        print(f"每日信号里找不到基准日 {base_date}", file=sys.stderr)
        return 3
    verdict = "买入" if a.get("verdict") == "buy" else "放弃"
    rng = f"{sid}!K{target_row}:L{target_row}"
    r = api("PUT", "https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/" + token + "/values",
            tok, {"valueRange": {"range": rng, "values": [[round(float(a.get("auctionRet") or 0), 2), verdict]]}})
    print(f"竞价回填: {'ok' if r.get('code') == 0 else '失败'}（{base_date} 第{target_row}行：{a.get('auctionRet')}% {verdict}）", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
