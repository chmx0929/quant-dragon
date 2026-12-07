#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 v7 策略口径与每日信号写入飞书表格页签（策略说明 / 每日信号与运行日志）。幂等。"""
from __future__ import annotations
import json, sys, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from scripts.feishu_track_sheet import tenant_token  # noqa: E402

TAB_SPEC = "策略说明"
TAB_SIG = "每日信号与运行日志"
from engine.v7_feishu_rows import rows as _feishu_rows

ROWS_SPEC = _feishu_rows()


def strategy_rows() -> list:
    """策略说明（合并策略分层后）：通用口径 + 各层买卖点 + 执行风控。"""
    from engine import v7_layers
    rows = [list(r) for r in ROWS_SPEC if r]
    rows.append([])
    rows.append(["各层买卖点（参数取 config/v7.py，与回测/实盘同源）"])
    rows.append(["层级", "买点", "卖点", "买点依据", "卖点依据"])
    for r in v7_layers._layers():
        rows.append([r["layer"], r["buy"], r["sell"], r["buy_why"], r["sell_why"]])
    rows.append([])
    rows.append(["执行与风控（跨层）", "规则", "依据"])
    for e in v7_layers.execution_rows():
        rows.append([e["item"], e["rule"], e["why"]])
    return rows

def api(method: str, url: str, tok: str, body: dict | None = None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", "Bearer " + tok)
    req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())


def ensure_tab(token: str, tok: str, title: str) -> str | None:
    base = "https://open.feishu.cn/open-apis/sheets/v3/spreadsheets/" + token
    meta = api("GET", base + "/sheets/query", tok)
    sheets = (meta.get("data") or {}).get("sheets") or []
    found = next((s for s in sheets if s.get("title") == title), None)
    if found is None:
        body = {"requests": [{"addSheet": {"properties": {"title": title, "index": 1}}}]}
        api("POST", "https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/" + token + "/sheets_batch_update", tok, body)
        meta = api("GET", base + "/sheets/query", tok)
        sheets = (meta.get("data") or {}).get("sheets") or []
        found = next((s for s in sheets if s.get("title") == title), None)
        print("[feishu] 新建页签", title)
    return found["sheet_id"] if found else None


def write(token: str, tok: str, sid: str, rows: list) -> bool:
    ncol = max(len(r) for r in rows)
    col = chr(ord("A") + ncol - 1)
    rng = f"{sid}!A1:V{len(rows)}"
    url = "https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/" + token + "/values"
    blank = [[""] * 22 for _ in range(200)]
    api("PUT", url, tok, {"valueRange": {"range": f"{sid}!A1:V200", "values": blank}})
    r = api("PUT", url, tok, {"valueRange": {"range": rng, "values": rows}})
    return r.get("code") == 0


def main() -> int:
    cfg = json.loads((ROOT / "config" / "feishu_sheet.json").read_text(encoding="utf-8"))
    token = cfg["spreadsheet_token"]
    tok = tenant_token()
    sid = ensure_tab(token, tok, TAB_SPEC)
    if not sid:
        print("页签创建失败", file=sys.stderr)
        return 2
    rows = strategy_rows()
    ok = write(token, tok, sid, rows)
    print("策略页签写入:", "ok" if ok else "失败", f"({len(rows)} 行)")
    # 信号写入合并页签（保留运行日志段）
    p = ROOT / "data" / "live" / "paper_v7.json"
    if p.exists():
        recs = json.loads(p.read_text(encoding="utf-8")).get("records", [])
        sig = [["基准日", "市场", "股票名称", "代码", "买点", "涨幅%", "成交额(亿)", "行业",
                "板块ETF", "所属概念", "放弃开盘价(≥此价不买)", "开盘计划"]]
        recs = sorted(recs, key=lambda x: str(x.get("date", "")), reverse=True)
        for r in recs[:120]:
            cs = r.get("candidates", [])
            mode = (r.get("entry_plan") or {}).get("mode")
            plan = {"full": "持仓中，仅观察", "unverified": "仓位待核对，仅观察",
                    "rotate": "旧仓卖成后同开盘换仓", "buy": "可新开仓"}.get(mode, "历史候选")
            if not cs:
                sig.append([r.get("date"), r.get("market"), "无新增候选", "", "", "", "", "", "", "", "", "空仓（无候选）"])
                continue
            for c in cs[:1]:
                sig.append([r.get("date"), r.get("market"), c.get("name", c.get("code")), c.get("code"),
                            c.get("type"), c.get("pct"), c.get("amt_yi"), c.get("sector", ""),
                            (c.get("sector_etf") or "") + (f"（{c.get('sector_etf_code')}）" if c.get("sector_etf_code") else ""),
                            "、".join(c.get("concepts") or []), c.get("abort_open_above", ""), plan])
        from scripts import feishu_merged as fm
        sid2 = fm.ensure_tab(token, tok, TAB_SIG, index=1)
        cur = fm.read(sid2, token, tok)
        logs, _ = fm.split(cur)
        ok2 = fm.write(sid2, token, tok, fm.compose(logs, sig))
        print("信号页签写入:", "ok" if ok2 else "失败", f"({len(sig)-1} 条)")
    print("https://my.feishu.cn/sheets/" + token)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
