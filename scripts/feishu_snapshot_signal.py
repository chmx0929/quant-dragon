#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把盘中快照选股命中的标的写进飞书「每日信号」（基准日 = 扫描时间）。

只在 reports/pick_snapshot.json 有候选时写一行，插在表头下方（最新在上）。
"""
from __future__ import annotations
import json, sys, urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
from scripts.feishu_track_sheet import tenant_token  # noqa: E402

TAB = "每日信号"
NCOL = 12


def api(method, url, tok, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", "Bearer " + tok)
    req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())


def main() -> int:
    fp = ROOT / "reports" / "pick_snapshot.json"
    if not fp.exists():
        print("无快照结果，跳过")
        return 0
    d = json.loads(fp.read_text(encoding="utf-8"))
    cands = d.get("candidates") or []
    if not cands:
        print("盘中无候选，不写入每日信号")
        return 0
    c = cands[0]
    stamp = datetime.now().strftime("%m-%d %H:%M")
    cfg = json.loads((ROOT / "config" / "feishu_sheet.json").read_text(encoding="utf-8"))
    token, tok = cfg["spreadsheet_token"], tenant_token()
    b = "https://open.feishu.cn/open-apis/sheets/v3/spreadsheets/" + token
    m = api("GET", b + "/sheets/query", tok)
    sid = [s["sheet_id"] for s in (m.get("data") or {}).get("sheets") or [] if s["title"] == TAB][0]
    url = "https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/" + token + "/values/" + sid + f"!A1:L200"
    v = api("GET", url, tok)
    rows = (((v.get("data") or {}).get("valueRange")) or {}).get("values") or []
    header = rows[0] if rows else ["基准日", "市场", "股票名称", "代码", "买点", "涨幅%", "成交额(亿)",
                                   "行业", "行业ETF", "所属概念", "次日竞价%", "竞价结论"]
    body = [r for r in rows[1:] if r and any(str(x).strip() for x in r)]
    if any(str(r[0]).strip() == stamp for r in body):
        print("同分钟已记录，跳过")
        return 0
    row = [stamp, d.get("market") or "", c.get("name") or "", c.get("code") or "",
           (c.get("type") or "") + "(盘中快照)", c.get("pct"), c.get("amt_yi"),
           c.get("sector") or "", (c.get("sector_etf") or "") + ("（" + str(c.get("sector_etf_code")) + "）" if c.get("sector_etf_code") else ""),
           "、".join(c.get("concepts") or []), "", ""]
    body = [row] + body[:199]
    api("PUT", "https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/" + token + "/values",
        tok, {"valueRange": {"range": f"{sid}!A1:L200", "values": [[""] * NCOL for _ in range(200)]}})
    r = api("PUT", "https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/" + token + "/values",
            tok, {"valueRange": {"range": f"{sid}!A1:L{len(body)+1}", "values": [header[:NCOL]] + body}})
    print(f"{TAB}: {'ok' if r.get('code') == 0 else '失败'}（盘中快照 {stamp} {c.get('name')}）", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
