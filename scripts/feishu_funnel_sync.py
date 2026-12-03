#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把选股漏斗写入飞书「选股漏斗」页签（最新基准日在上）。"""
from __future__ import annotations
import json, sys, urllib.request
from pathlib import Path

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
from scripts.feishu_track_sheet import tenant_token  # noqa: E402

TAB = "选股漏斗"


def api(method, url, tok, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", "Bearer " + tok)
    req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())


def _s(v):
    return "" if v is None else v


def main() -> int:
    cfg = json.loads((ROOT / "config" / "feishu_sheet.json").read_text(encoding="utf-8"))
    token, tok = cfg["spreadsheet_token"], tenant_token()
    base = "https://open.feishu.cn/open-apis/sheets/v3/spreadsheets/" + token
    meta = api("GET", base + "/sheets/query", tok)
    sheets = (meta.get("data") or {}).get("sheets") or []
    tab = next((s for s in sheets if s.get("title") == TAB), None)
    if tab is None:
        api("POST", "https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/" + token + "/sheets_batch_update",
            tok, {"requests": [{"addSheet": {"properties": {"title": TAB, "index": 2}}}]})
        meta = api("GET", base + "/sheets/query", tok)
        sheets = (meta.get("data") or {}).get("sheets") or []
        tab = next(s for s in sheets if s.get("title") == TAB)
    sid = tab["sheet_id"]
    fp = ROOT / "reports" / "funnel_v7.json"
    if not fp.exists():
        print("缺 reports/funnel_v7.json，先跑 funnel_v7.py", file=sys.stderr)
        return 2
    d = json.loads(fp.read_text(encoding="utf-8"))
    layers = d.get("layers") or []
    rows = [["基准日", "层级", "剩余", "本层剔除", "剩余个股（个位数时列出）"]]
    _c0 = ("；".join((layers[0].get("codes") or [])[:10])
           if layers and (layers[0].get("cut") or 0) <= 10 else "")
    rows.append([_s(d.get("date", "")), "① 主板非ST", _s(layers[0]["left"]) if layers else "", "—", _s(_c0)])
    for L in layers[1:]:
        _left = L.get("left") or 0
        _cut = L.get("cut")
        _cs = L.get("codes") or []
        rows.append([str(d.get("date", "")), str(L.get("name", "")), str(_left),
                     "" if _cut is None else str(_cut),
                     "；".join(_cs[:10]) if (_cut or 0) <= 10 else ""])
    url = "https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/" + token + "/values"
    api("PUT", url, tok, {"valueRange": {"range": f"{sid}!A1:E200", "values": [[""] * 5 for _ in range(200)]}})
    r = api("PUT", url, tok, {"valueRange": {"range": f"{sid}!A1:E{len(rows)}", "values": rows}})
    print(f"{TAB}: {'ok' if r.get('code') == 0 else '失败'}（{len(rows)-1} 行，基准日 {d.get('date')}）", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
