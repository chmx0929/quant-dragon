#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""飞书独立页签读写。按完整区域单次提交，避免清空成功而内容写入失败。"""
from __future__ import annotations
import json, sys, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from scripts.feishu_track_sheet import tenant_token  # noqa: E402

def cfg_token(project=None):
    from scripts.feishu_projects import token as _project_token
    return _project_token(project), tenant_token()


def api(method, url, tok, body=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", "Bearer " + tok)
    req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=30) as r:
        result = json.loads(r.read().decode())
    if result.get("code") != 0:
        raise RuntimeError(f"飞书 {method} 失败，错误码 {result.get('code')}")
    return result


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


def read(sid, token, tok, ncol=22, nrow=400):
    col = chr(ord("A") + ncol - 1)
    url = "https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/" + token + "/values/" + sid + "!A1:" + col + str(nrow)
    v = api("GET", url + "?valueRenderOption=ToString", tok)
    rows = (((v.get("data") or {}).get("valueRange")) or {}).get("values") or []
    return [[("" if x is None else str(x)) for x in (r or [])] for r in rows]


def write(sid, token, tok, rows, ncol=22, nrow=400):
    col = chr(ord("A") + ncol - 1)
    url = "https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/" + token + "/values"
    if not rows or not 1 <= ncol <= 26 or any(len(r) > ncol for r in rows):
        raise ValueError("空表或列数超出范围，拒绝覆盖")
    values = [list(r) + [""] * (ncol - len(r)) for r in rows]
    values.extend([[""] * ncol for _ in range(nrow - len(rows))])
    result = api("PUT", url, tok, {"valueRange": {
        "range": f"{sid}!A1:{col}{len(values)}", "values": values}})
    return result.get("code") == 0
