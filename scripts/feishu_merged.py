#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""飞书表格通用读写 helper（页签/单元格 API）。

2026-12-08 起「每日信号」与「运行日志」已拆成两个独立页签，
`split()/compose()` 保留仅供旧脚本/迁移参考，新代码直接读写各自页签。
"""
from __future__ import annotations
import json, sys, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from scripts.feishu_track_sheet import tenant_token  # noqa: E402

LOG_HEAD = ["时间", "任务", "结果", "备注"]
SEP = ["—— 每日信号（按基准日倒序） ——"]


def cfg_token():
    cfg = json.loads((ROOT / "config" / "feishu_sheet.json").read_text(encoding="utf-8"))
    return cfg["spreadsheet_token"], tenant_token()


def api(method, url, tok, body=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", "Bearer " + tok)
    req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())


def list_tabs(token, tok):
    b = "https://open.feishu.cn/open-apis/sheets/v3/spreadsheets/" + token
    m = api("GET", b + "/sheets/query", tok)
    return (m.get("data") or {}).get("sheets") or []


def ensure_tab(token, tok, title, index=1):
    for s in list_tabs(token, tok):
        if s.get("title") == title:
            return s.get("sheet_id") or s.get("sheetId")
    api("POST", "https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/" + token + "/sheets_batch_update",
        tok, {"requests": [{"addSheet": {"properties": {"title": title, "index": index}}}]})
    for s in list_tabs(token, tok):
        if s.get("title") == title:
            return s.get("sheet_id") or s.get("sheetId")
    raise RuntimeError("建页签失败: " + title)


def delete_tab(token, tok, title):
    for s in list_tabs(token, tok):
        if s.get("title") == title:
            sid = s.get("sheet_id") or s.get("sheetId")
            api("POST", "https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/" + token + "/sheets_batch_update",
                tok, {"requests": [{"deleteSheet": {"sheetId": sid}}]})
            return True
    return False


def read(sid, token, tok, ncol=22, nrow=400):
    col = chr(ord("A") + ncol - 1)
    url = "https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/" + token + "/values/" + sid + "!A1:" + col + str(nrow)
    v = api("GET", url + "?valueRenderOption=ToString", tok)
    rows = (((v.get("data") or {}).get("valueRange")) or {}).get("values") or []
    return [[("" if x is None else str(x)) for x in r] for r in rows]


def write(sid, token, tok, rows, ncol=22, nrow=400):
    col = chr(ord("A") + ncol - 1)
    url = "https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/" + token + "/values"
    api("PUT", url, tok, {"valueRange": {"range": sid + "!A1:" + col + str(nrow),
                            "values": [[""] * ncol for _ in range(nrow)]}})
    r = api("PUT", url, tok, {"valueRange": {"range": sid + "!A1:" + col + str(len(rows)), "values": rows}})
    return r.get("code") == 0


def split(rows):
    """把合并页签拆成 (logs, signals)；缺段时给空。"""
    logs, sig = [], []
    idx = None
    for i, r in enumerate(rows):
        if r and str(r[0]).strip().startswith("基准日"):
            idx = i
            break
    body = rows[1:idx] if idx is not None else rows[1:]
    # ★ 2026-12-07 修：分隔行不能并入日志段，否则每写一次就多一行（曾累积 23 行）
    logs = [r for r in body if r and any(str(x).strip() for x in r)
            and not str(r[0]).startswith("—— 每日信号")]
    logs = [r for r in logs if str(r[0]).strip() != "时间"]
    if idx is not None:
        sig = [r for r in rows[idx:] if r and any(str(x).strip() for x in r)]
    return logs, sig


def compose(logs, sig):
    out = [LOG_HEAD] + logs[:300] + [SEP] + sig
    return out