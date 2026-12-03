#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把所有定时任务的运行结果写入飞书「运行日志」页签（最新在上）。

用法：
  python scripts/feishu_runlog_sync.py --task "09:00 选股" --status ok --note "基准日20261202 候选0"
"""
from __future__ import annotations
import argparse, json, sys, urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
from scripts.feishu_track_sheet import tenant_token  # noqa: E402

TAB = "运行日志"
HEAD = ["时间", "任务", "结果", "备注"]


def api(method, url, tok, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", "Bearer " + tok)
    req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--task", required=True)
    ap.add_argument("--status", default="ok")
    ap.add_argument("--note", default="")
    a = ap.parse_args()
    cfg = json.loads((ROOT / "config" / "feishu_sheet.json").read_text(encoding="utf-8"))
    token, tok = cfg["spreadsheet_token"], tenant_token()
    b = "https://open.feishu.cn/open-apis/sheets/v3/spreadsheets/" + token
    m = api("GET", b + "/sheets/query", tok)
    sheets = (m.get("data") or {}).get("sheets") or []
    tab = next((s for s in sheets if s.get("title") == TAB), None)
    if tab is None:
        api("POST", "https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/" + token + "/sheets_batch_update",
            tok, {"requests": [{"addSheet": {"properties": {"title": TAB, "index": 4}}}]})
        m = api("GET", b + "/sheets/query", tok)
        sheets = (m.get("data") or {}).get("sheets") or []
        tab = next(s for s in sheets if s.get("title") == TAB)
    sid = tab["sheet_id"]
    url = "https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/" + token + "/values/" + sid + "!A1:D300"
    v = api("GET", url, tok)
    old = (((v.get("data") or {}).get("valueRange")) or {}).get("values") or []
    body = [r for r in old[1:] if r and any(str(x).strip() for x in r)]
    now = datetime.now().strftime("%m-%d %H:%M")
    body = [r for r in body if not (str(r[0]).strip() == now and str(r[1]).strip() == a.task)]
    body = [[now, a.task, a.status, a.note]] + body[:298]
    api("PUT", "https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/" + token + "/values",
        tok, {"valueRange": {"range": f"{sid}!A1:D300", "values": [[""] * 4 for _ in range(300)]}})
    r = api("PUT", "https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/" + token + "/values",
            tok, {"valueRange": {"range": f"{sid}!A1:D{len(body)+1}", "values": [HEAD] + body}})
    print(f"{TAB}: {'ok' if r.get('code') == 0 else '失败'}（{a.task} {a.status}）", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
