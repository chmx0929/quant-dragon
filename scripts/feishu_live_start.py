#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把「实盘启动口径」写进飞书表格的新页签（幂等：已存在则覆盖内容）。

用法：python scripts/feishu_live_start.py
"""
from __future__ import annotations

import json
import sys
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from scripts.feishu_track_sheet import tenant_token  # noqa: E402

TAB = "实盘启动"
ROWS = [
    ["项目", "口径", "备注"],
    ["启动日期", "2026-12-01", "用户确认"],
    ["主推", "低吸（题材池）+ Ridge(sel3) 打分", "单仓 100%，持 1 日，不设止损"],
    ["备选", "右侧（百亿+/多头排列/放量 2-9.5%）", "仅主推缺席时使用"],
    ["买点", "9:30-10:30 回踩 VWAP 才买", "10:30 仍未回踩 ⇒ 不追、当日空仓"],
    ["卖点", "次日开盘", "hold 1"],
    ["实测·回踩VWAP", "相对胜率 63.2% / +1.39%/笔", "95 个信号，含成本"],
    ["实测·开盘买", "相对胜率 58.9% / +0.88%/笔", "对照"],
    ["实测·10:30追买", "相对胜率 45.3% / +0.26%/笔", "最差，故不追"],
    ["台账", "18:30 自动结算", "记录 choose_reason / entry_method"],
    ["风险", "单仓 100% + 无止损", "单笔 -10% 即账户 -10%，建议小资金试跑"],
    ["声明", "仅为量化研究参考，不构成投资建议", ""],
]


def api(method: str, url: str, tok: str, body: dict | None = None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", "Bearer " + tok)
    req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())


def main() -> int:
    cfg = json.loads((ROOT / "config" / "feishu_sheet.json").read_text(encoding="utf-8"))
    token = cfg["spreadsheet_token"]
    tok = tenant_token()
    base = "https://open.feishu.cn/open-apis/sheets/v3/spreadsheets/" + token
    meta = api("GET", base + "/sheets/query", tok)
    sheets = (meta.get("data") or {}).get("sheets") or []
    found = next((s for s in sheets if s.get("title") == TAB), None)
    if found is None:
        body = {"requests": [{"addSheet": {"properties": {"title": TAB, "index": 1}}}]}
        r = api("POST", "https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/" + token + "/sheets_batch_update", tok, body)
        if not (r.get("data") or {}).get("replies"):
            print("addSheet 失败:", json.dumps(r, ensure_ascii=False)[:200], file=sys.stderr)
            return 2
        meta = api("GET", base + "/sheets/query", tok)
        sheets = (meta.get("data") or {}).get("sheets") or []
        found = next((s for s in sheets if s.get("title") == TAB), None)
        print("[feishu] 新建页签", TAB)
    if found is None:
        print("找不到页签", file=sys.stderr)
        return 2
    sid = found["sheet_id"]
    rng = f"{sid}!A1:C{len(ROWS)}"
    url = "https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/" + token + "/values"
    r = api("PUT", url, tok, {"valueRange": {"range": rng, "values": ROWS}})
    ok = (r.get("code") == 0)
    print(("写表: 200 " if ok else "写表失败: ") + json.dumps(r.get("msg") or "", ensure_ascii=False))
    print("https://my.feishu.cn/sheets/" + token)
    return 0 if ok else 3


if __name__ == "__main__":
    raise SystemExit(main())
