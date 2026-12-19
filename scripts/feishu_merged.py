#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""飞书独立页签读写。按完整区域单次提交，避免清空成功而内容写入失败。"""

from __future__ import annotations
import json
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from scripts.feishu_track_sheet import tenant_token as tenant_token  # noqa: E402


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
    tabs = (m.get("data") or {}).get("sheets")
    if not isinstance(tabs, list) or not all(
        isinstance(t, dict) and t.get("title") for t in tabs
    ):
        raise RuntimeError("飞书页签清单不完整，停止写入")
    return tabs


def _find(token, tok, title):
    found = [tab for tab in list_tabs(token, tok) if tab["title"] == title]
    if not found:
        return None
    sid = found[0].get("sheet_id") or found[0].get("sheetId")
    if len(found) != 1 or not isinstance(sid, str) or not sid.strip():
        raise RuntimeError("飞书目标页签标识缺失或重复")
    return sid


def ensure_tab(token, tok, title, index=1):
    sid = _find(token, tok, title)
    if sid:
        return sid
    api(
        "POST",
        "https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/"
        + token
        + "/sheets_batch_update",
        tok,
        {"requests": [{"addSheet": {"properties": {"title": title, "index": index}}}]},
    )
    sid = _find(token, tok, title)
    if sid:
        return sid
    raise RuntimeError("建页签失败: " + title)


def read(sid, token, tok, ncol=22, nrow=400):
    col = chr(ord("A") + ncol - 1)
    url = (
        "https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/"
        + token
        + "/values/"
        + sid
        + "!A1:"
        + col
        + str(nrow)
    )
    v = api("GET", url + "?valueRenderOption=ToString", tok)
    # 缺失 valueRange 或 values 是无效响应，不能误判成空表后从 A1 覆写。
    block = (v.get("data") or {}).get("valueRange")
    if not isinstance(block, dict) or not isinstance(block.get("values"), list):
        raise RuntimeError("飞书读取未返回有效单元格区域")
    if "range" in block and str(block["range"]).partition("!")[0] != sid:
        raise RuntimeError("飞书读回页签标识不符")
    rows = block["values"]
    if len(rows) > nrow or any(not isinstance(r, list) or len(r) > ncol for r in rows):
        raise RuntimeError("飞书读回区域形状异常")
    return [[("" if x is None else str(x)) for x in (r or [])] for r in rows]
