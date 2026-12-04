#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把盘中扫描（板块强弱 + 量能）追加到飞书「盘中监控」页签（最新在最上）。"""
from __future__ import annotations
import json, sys, urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from scripts.feishu_track_sheet import tenant_token  # noqa: E402
TAB = "盘中监控"


def api(method, url, tok, body=None):
    data = json.dumps(body).encode() if body is not None else None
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
        tab = next(s for s in (meta.get("data") or {}).get("sheets") or [] if s.get("title") == TAB)
    sid = tab["sheet_id"]
    sec = json.loads((ROOT / "reports" / "sector_hourly.json").read_text(encoding="utf-8"))
    vol_path = ROOT / "reports" / "market_volume.json"
    vol = json.loads(vol_path.read_text(encoding="utf-8")) if vol_path.exists() else {}
    cw = []
    cpath = ROOT / "reports" / "concept_watch.json"
    if cpath.exists():
        try:
            cw = json.loads(cpath.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            print(f"[warn] 概念监控读取失败：{exc}", file=sys.stderr)
            cw = []
    _sent = ""
    try:
        _sp = ROOT / "reports" / "sentiment_intraday.json"
        if _sp.exists():
            _sj = json.loads(_sp.read_text(encoding="utf-8"))
            _sent = f'{_sj.get("score")}（{("盘中" if _sj.get("session") == "盘中" else "收盘后")}）'
    except Exception as exc:  # noqa: BLE001
        print(f"[warn] 情绪分读取失败：{exc}", file=sys.stderr)
        _sent = ""
    rows = sec.get("rows") or []
    top = rows[:3]
    bot = rows[-1:] if rows else []
    fmt = lambda r: f"{r['industry']} {r['today_pct']:+.2f}%/5日{r['strength5']:+.2f}%"
    fcon = lambda r: f"{r['concept']} {r['pct']:+.2f}%/5日{r['s5']:+.2f}%"
    now = datetime.now()
    today_md = now.strftime("%m-%d")
    row = [now.strftime("%m-%d %H:%M:%S"),
           "; ".join(fmt(r) for r in top),
           "; ".join(fmt(r) for r in bot),
           vol.get("today_amt_yi"), vol.get("projected_amt_yi"),
           vol.get("ratio_vs_avg20"), vol.get("verdict", ""),
           "; ".join(fcon(r) for r in cw[:3]),
           "; ".join(fcon(r) for r in cw[-2:]),
           _sent]
    header = ["时间", "最强3行业", "最弱1行业", "累计成交额(亿)", "折算全天(亿)", "vs20日均量", "判定",
              "最强3概念(5日)", "最弱2概念(5日)", "情绪分"]
    url = "https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/" + token + "/values"
    old = []
    try:
        v = api("GET", url + "/" + sid + "!A1:V200", tok)
        old = (((v.get("data") or {}).get("valueRange") or {}).get("values")) or []
    except Exception:  # noqa: BLE001
        old = []
    body = [r for r in old[1:] if r and any(c not in (None, "", "None") for c in r)]
    # ★ 每个交易日清零：表里已有行都不是今天的 → 全部丢弃，从今天第一条开始记
    if body and not str(body[0][0]).startswith(today_md):
        body = []
    # 同一秒重复执行才去重；不同时间点一律追加（最新在上）
    body = [r for r in body if str(r[0]).strip() != row[0]]
    body = [row] + body[:199]
    api("PUT", url, tok, {"valueRange": {"range": f"{sid}!A1:V200", "values": [[""] * 22 for _ in range(200)]}})
    r = api("PUT", url, tok, {"valueRange": {"range": f"{sid}!A1:J{len(body)+1}", "values": [header] + body}})
    print(f"{TAB}: {'ok' if r.get('code') == 0 else '失败'}（{len(body)} 行）", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
