#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""将 H01 的 live 报告追加到飞书「回马枪信号」。不下单。
默认读当天文件，--file 允许指定历史 live 文件，拒绝 replay。--dry-run 只在本地预览。
实际写入时重写表头、追加记录，重复调用不去重。"""

from __future__ import annotations
import argparse
import json
import sys
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from scripts.feishu_track_sheet import tenant_token  # noqa: E402
from scripts.feishu_projects import token as project_token  # noqa: E402
from datahub.realtime import SHANGHAI  # noqa: E402

TAB = "回马枪信号"
MOUTH = "纸面观察，14:50 快照，涨停不追，扣费回测亏损"
COLS = [
    "日期",
    "扫描时间",
    "模式",
    "状态",
    "信号数",
    "候选池",
    "代码",
    "名称",
    "板块",
    "首板日",
    "D+",
    "信号参考价",
    "止损",
    "止盈",
    "备注",
    "口径",
]


def api(method, url, tok, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", "Bearer " + tok)
    req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=30) as r:
        result = json.loads(r.read().decode())
    if result.get("code") != 0:
        raise RuntimeError(f"飞书接口失败 {result.get('code')} {result.get('msg')}")
    return result


def sheet_rows(d, sync_time):
    """仅生成行，不取令牌、不联网。"""
    sig = d.get("signals") or []
    n_candidates = d.get("candidate_pool", len(d.get("candidates") or []))
    date = str(d.get("date") or "")
    ts = (d.get("snapshot") or {}).get("quote_ts")
    now = f"{ts[8:10]}:{ts[10:12]}:{ts[12:14]}" if ts and len(ts) == 14 else sync_time
    status = "skipped" if d.get("skipped") else ("ok" if sig else "no_signal")
    if d.get("exit_code"):
        status = "error"
    note = str(d.get("note") or d.get("skipped") or "")
    rows = []
    rows.append(
        [
            date,
            now,
            str(d.get("mode") or "live"),
            status,
            str(len(sig)),
            str(n_candidates),
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            note[:180],
            MOUTH,
        ]
    )
    for h in sig:
        rows.append(
            [
                date,
                now,
                "live",
                "signal",
                str(len(sig)),
                str(n_candidates),
                str(h.get("code") or ""),
                str(h.get("name") or ""),
                str(h.get("sector") or ""),
                str(h.get("board_date") or ""),
                f"D+{h.get('k', '')}",
                str(h.get("entry") or ""),
                str(h.get("stop_px") or ""),
                str(h.get("target_px") or ""),
                str(h.get("precheck") or "")[:180],
                MOUTH,
            ]
        )
    return rows


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", default="")
    ap.add_argument("--dry-run", action="store_true", help="只打印表格数据，不联网")
    a = ap.parse_args()
    now = datetime.now(SHANGHAI)
    today = now.strftime("%Y%m%d")
    fp = Path(a.file) if a.file else ROOT / f"reports/hmq_live_{today}.json"
    if not fp.is_file():
        print("缺扫描产物，请先运行 H01 扫描", file=sys.stderr)
        return 2
    d = json.loads(fp.read_text(encoding="utf-8"))
    date = d.get("date")
    if d.get("mode") != "live" or not date or (not a.file and date != today):
        print("拒绝同步日期不符或回放产物", file=sys.stderr)
        return 2
    rows = sheet_rows(d, now.strftime("%H:%M:%S"))
    if a.dry_run:
        print(json.dumps(rows, ensure_ascii=False))
        return 0
    token = project_token("huimaqiang")
    if not token:
        print("缺回马枪表格配置，拒绝写入其它项目", file=sys.stderr)
        return 2
    tok = tenant_token()
    base = "https://open.feishu.cn/open-apis/sheets/v3/spreadsheets/" + token
    meta = api("GET", base + "/sheets/query", tok)
    sheets = (meta.get("data") or {}).get("sheets") or []
    tab = next((s for s in sheets if s.get("title") == TAB), None)
    if tab is None:
        api(
            "POST",
            "https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/" + token + "/sheets_batch_update",
            tok,
            {"requests": [{"addSheet": {"properties": {"title": TAB, "index": len(sheets)}}}]},
        )
        meta = api("GET", base + "/sheets/query", tok)
        sheets = (meta.get("data") or {}).get("sheets") or []
        tab = next(s for s in sheets if s.get("title") == TAB)
    sid = tab["sheet_id"]
    url = "https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/" + token + "/values"
    # 表头每次都写：新增「口径」列后，旧表也能自动补表头。
    api("PUT", url, tok, {"valueRange": {"range": f"{sid}!A1:P1", "values": [COLS]}})
    # 长表分段检查所有已分配行，避免每次覆盖第 1001 行。
    allocated = int((tab.get("grid_properties") or {}).get("row_count") or 1000)
    last = 0
    for start in range(1, allocated + 1, 1000):
        end = min(start + 999, allocated)
        part = api("GET", url + f"/{sid}!A{start}:P{end}", tok)
        values = ((part.get("data") or {}).get("valueRange") or {}).get("values") or []
        for i, r in enumerate(values, start):
            if any(x is not None and str(x).strip() for x in r):
                last = i
    if not last:
        raise RuntimeError("飞书表头未读到，已停止写入")
    if last + len(rows) > allocated:
        raise RuntimeError("回马枪页签剩余行数不足，已停止写入")
    start = max(last + 1, 2)
    api(
        "PUT", url, tok, {"valueRange": {"range": f"{sid}!A{start}:P{start + len(rows) - 1}", "values": rows}}
    )
    print(f"{TAB}: ok（{len(rows)} 行，日期 {date}）", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
