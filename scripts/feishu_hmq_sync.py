#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 H01 尾盘回马枪最新扫描结果写入飞书「回马枪信号」页签（只读信号，不下单）。"""
from __future__ import annotations
import argparse, json, sys, urllib.request
from datetime import datetime
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from scripts.feishu_track_sheet import tenant_token  # noqa: E402
TAB = "回马枪信号"
MOUTH = "纸面·理想+312.66%/跳空后+43.59%·未通过压力测试"
COLS = ["日期", "扫描时间", "模式", "状态", "信号数", "候选池", "代码", "名称", "板块", "首板日", "D+", "入场价", "止损", "止盈", "备注", "口径"]
def api(method, url, tok, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", "Bearer " + tok)
    req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", default="")
    a = ap.parse_args()
    cfg = json.loads((ROOT / "config" / "feishu_sheet.json").read_text(encoding="utf-8"))
    token, tok = cfg["spreadsheet_token"], tenant_token()
    base = "https://open.feishu.cn/open-apis/sheets/v3/spreadsheets/" + token
    meta = api("GET", base + "/sheets/query", tok)
    sheets = (meta.get("data") or {}).get("sheets") or []
    tab = next((s for s in sheets if s.get("title") == TAB), None)
    if tab is None:
        api("POST", "https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/" + token + "/sheets_batch_update",
            tok, {"requests": [{"addSheet": {"properties": {"title": TAB, "index": len(sheets)}}}]})
        meta = api("GET", base + "/sheets/query", tok)
        sheets = (meta.get("data") or {}).get("sheets") or []
        tab = next(s for s in sheets if s.get("title") == TAB)
    sid = tab["sheet_id"]
    if a.file:
        fp = Path(a.file)
    else:
        fs = sorted((ROOT / "reports").glob("hmq_live_*.json"))
        if not fs:
            print("缺 reports/hmq_live_*.json，先跑 scripts/huimaqiang_scan.py --mode live", file=sys.stderr)
            return 2
        fp = fs[-1]
    d = json.loads(fp.read_text(encoding="utf-8"))
    sig = d.get("signals") or []
    cand = d.get("candidates") or []
    date = str(d.get("date") or "")
    now = datetime.now().strftime("%H:%M:%S")
    status = "skipped" if d.get("skipped") else ("ok" if sig else "no_signal")
    note = str(d.get("note") or d.get("skipped") or "")
    rows = []
    rows.append([date, now, str(d.get("mode") or "live"), status, str(len(sig)), str(len(cand)),
                 "", "", "", "", "", "", "", "", note[:180], MOUTH])
    for h in sig:
        rows.append([date, now, "live", "signal", str(len(sig)), str(len(cand)),
                     str(h.get("code") or ""), str(h.get("name") or ""), str(h.get("sector") or ""),
                     str(h.get("board_date") or ""), f"D+{h.get('k', '')}",
                     str(h.get("entry") or ""), str(h.get("stop_px") or ""), str(h.get("target_px") or ""),
                     str(h.get("precheck") or "")[:180], MOUTH])
    url = "https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/" + token + "/values"
    # 表头每次都写：新增「口径」列后，旧表也能自动补表头。
    api("PUT", url, tok, {"valueRange": {"range": f"{sid}!A1:P1", "values": [COLS]}})
    cur = api("GET", url + f"/{sid}!A1:P1000", tok)
    vals = ((cur.get("data") or {}).get("valueRange") or {}).get("values") or []
    last = 0
    for i, r in enumerate(vals, 1):
        if any(x is not None and str(x).strip() for x in r): last = i
    if last == 0:
        last = 1
    start = max(last + 1, 2)
    api("PUT", url, tok, {"valueRange": {"range": f"{sid}!A{start}:P{start+len(rows)-1}", "values": rows}})
    print(f"{TAB}: ok（{len(rows)} 行，日期 {date}）", file=sys.stderr)
    return 0
if __name__ == "__main__":
    raise SystemExit(main())
