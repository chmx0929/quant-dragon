#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Auxiliary Tushare MCP client (HTTP Streamable MCP).

Primary data path remains Python tushare SDK. This script is for comparing /
calling the MCP endpoint. The token URL is read from:
  - env TUSHARE_MCP_URL, or
  - C:/Users/<user>/.dsh/secrets/tushare_mcp_url.txt
Never print the URL/token.

Examples:
  python scripts/tushare_mcp_client.py --list
  python scripts/tushare_mcp_client.py --api daily --params '{"ts_code":"000001.SZ","start_date":"20261101","end_date":"20261113"}'
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

import requests

SECRET = Path.home() / ".dsh" / "secrets" / "tushare_mcp_url.txt"
HEADERS = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}


def _url() -> str:
    u = os.environ.get("TUSHARE_MCP_URL", "").strip()
    if not u and SECRET.exists():
        u = SECRET.read_text(encoding="utf-8").strip()
    if not u:
        raise SystemExit("缺 TUSHARE_MCP_URL 或 ~/.dsh/secrets/tushare_mcp_url.txt")
    return u


def _parse(text: str) -> dict:
    m = re.search(r"data:\s*(\{.*\})", text, re.S)
    return json.loads(m.group(1)) if m else json.loads(text)


def rpc(method: str, params: dict | None = None, ident: int = 1) -> dict:
    r = requests.post(_url(), headers=HEADERS,
                      json={"jsonrpc": "2.0", "id": ident, "method": method, "params": params or {}},
                      timeout=60)
    r.raise_for_status()
    return _parse(r.text)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--api", default=None)
    ap.add_argument("--params", default="{}")
    a = ap.parse_args()
    if a.list:
        out = rpc("tools/list")
        tools = out.get("result", {}).get("tools", [])
        print(json.dumps({"count": len(tools), "names": [t.get("name") for t in tools]}, ensure_ascii=False, indent=2))
        return 0
    if not a.api:
        ap.error("需要 --list 或 --api")
    out = rpc("tools/call", {"name": a.api, "arguments": json.loads(a.params)})
    res = out.get("result", {})
    if res.get("isError"):
        print(json.dumps(res, ensure_ascii=False, indent=2)); return 1
    for c in res.get("content", []):
        print(c.get("text", ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
