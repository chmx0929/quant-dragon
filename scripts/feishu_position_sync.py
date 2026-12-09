#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""同步 v7 持仓到飞书「持仓监控」页签：现价、涨跌幅、持有天数、还需持有、预计卖出日、卖点状态。

只记价格与涨跌幅，不记股数/金额。
卖点状态与「预计卖出日」均取自收盘权威 reports/exit_v7.json；
更新时间=该状态判定时间（exit_v7.generated_at）。
★ 2026-12-09（F1）：加「还需持有 / 预计卖出日」两列。动机是「持有满 3 日」的真实执行日
  是**买入后第 4 个交易日开盘**，而网格里 hold=2/hold=4 都掉约 90% ⇒ 不能让人自己数日历。
  两列都来自 exit_v7 的计算结果，本脚本只负责展示，不在本地重算（避免第二套口径）。
净值块（实盘/回测）由 feishu_nav_sync 写在持仓下方 A/B 列；本脚本保留该块（含重读与本地重建兜底）。
"""
from __future__ import annotations
import argparse, json, sys, time, urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from scripts.feishu_track_sheet import tenant_token  # noqa: E402
from datahub.realtime import fetch_quotes  # noqa: E402

TAB = "持仓监控"
NCOL = 11
HEAD = ["代码", "名称", "买入日", "买入价", "现价", "涨跌%", "持仓天数", "还需持有",
        "预计卖出日", "卖点状态", "更新时间"]


def _d8(v) -> str:
    """20261214 → 2026-12-14；非 8 位原样返回。"""
    s = str(v or "")
    return f"{s[:4]}-{s[4:6]}-{s[6:]}" if len(s) == 8 and s.isdigit() else s


def api(method, url, tok, body=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", "Bearer " + tok)
    req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())


def _exit_map() -> tuple[dict, str]:
    p = ROOT / "reports" / "exit_v7.json"
    if not p.exists():
        return {}, ""
    d = json.loads(p.read_text(encoding="utf-8").replace("NaN", "null"))
    gen = str(d.get("generated_at") or "")
    upd = ""
    if gen:
        try:
            upd = datetime.fromisoformat(gen).strftime("%Y-%m-%d %H:%M")
        except ValueError:
            upd = gen[:16].replace("T", " ")
    return {(r.get("code"), str(r.get("entry_date") or "")): r for r in (d.get("positions") or [])}, upd


def status_of(rec: dict | None) -> str:
    if not rec:
        return "尚无卖点数据（先跑 exit_v7）"
    action = str(rec.get("action") or "hold")
    reasons = [str(x) for x in (rec.get("reasons") or [])]
    if action == "sell":
        return "卖出：" + ("、".join(reasons) if reasons else "触发规则")
    if action == "nodata":
        return "无当日行情（停牌/缺数据）"
    return "持有（未触发）" if not reasons else "持有：" + "、".join(reasons)


def _nav_rows_from_local() -> list[list[str]]:
    """净值块兜底：直接读本地基准/净值产物（与 feishu_nav_sync 同格式）。"""
    try:
        base = json.loads((ROOT / "reports" / "v7_base_latest.json").read_text(encoding="utf-8"))
        nav = json.loads((ROOT / "reports" / "v7_nav.json").read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return []
    live_ret, n_live = 0.0, 0
    f = ROOT / "data" / "live" / "trade_log.jsonl"
    if f.exists():
        mult = 1.0
        for line in f.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            if r.get("ret_pct") is None:
                continue
            mult *= 1 + float(r["ret_pct"]) / 100.0
            n_live += 1
        live_ret = (mult - 1) * 100
    return [
        ["—— 净值闭环（实盘 / 回测；与上方持仓无关，A/B 两列）", ""],
        ["口径", "数值"],
        ["【净值】实盘已平仓（成交价毛收益）", f"{live_ret:+.2f}%（{n_live} 笔）"],
        ["【净值】回测基准",
         f"已平仓净 {base.get('net_cum', 0):+.2f}% / 含期末估值净 {nav.get('net_cum_pct', 0):+.2f}% "
         f"/ 成本后日回撤 {nav.get('mdd_net_nav_pct', 0):.2f}%"],
    ]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--positions", default=str(ROOT / "data" / "live" / "v7_positions.json"))
    a = ap.parse_args()
    cfg = json.loads((ROOT / "config" / "feishu_sheet.json").read_text(encoding="utf-8"))
    token, tok = cfg["spreadsheet_token"], tenant_token()
    base = "https://open.feishu.cn/open-apis/sheets/v3/spreadsheets/" + token
    meta = api("GET", base + "/sheets/query", tok)
    tab = next((s for s in (meta.get("data") or {}).get("sheets") or [] if s.get("title") == TAB), None)
    if tab is None:
        api("POST", "https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/" + token + "/sheets_batch_update",
            tok, {"requests": [{"addSheet": {"properties": {"title": TAB, "index": 1}}}]})
        meta = api("GET", base + "/sheets/query", tok)
        tab = next(s for s in (meta.get("data") or {}).get("sheets") or [] if s.get("title") == TAB)
    sid = tab["sheet_id"]
    vals = "https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/" + token + "/values"

    def _read_rows():
        rng = api("GET", vals + "/" + sid + "!A1:M400", tok)
        return [[("" if c is None else str(c)) for c in (r + [""] * NCOL)[:NCOL]]
                for r in rng["data"]["valueRange"]["values"]]

    cur = _read_rows()

    def _nav_block(rs):
        for i, r in enumerate(rs):
            if str(r[0]).startswith("—— 净值闭环"):
                return [[("" if c is None else str(c)) for c in (x + [""] * NCOL)[:NCOL]] for x in rs[i:] if any(str(v).strip() for v in x)]
        return [r for r in rs if str(r[0]).startswith("【净值】")]

    nav_rows = _nav_block(cur)
    if not nav_rows:
        time.sleep(0.5)
        nav_rows = _nav_block(_read_rows())
    if not nav_rows:
        nav_rows = _nav_rows_from_local()

    pos = []
    pp = Path(a.positions)
    if pp.exists():
        pos = json.loads(pp.read_text(encoding="utf-8")).get("positions", [])
    pos = sorted(pos, key=lambda x: str(x.get("entry_date", "")), reverse=True)
    ex, upd0 = _exit_map()
    codes = [p["code"] for p in pos]
    q = {}
    if codes:
        try:
            q, _ = fetch_quotes(codes)
        except Exception:  # noqa: BLE001
            q = {}
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    rows = [HEAD]
    for p in pos:
        c = p["code"]
        v = q.get(c) or {}
        d0 = str(p.get("entry_date") or p.get("date") or "")
        rec = ex.get((c, d0)) or {}
        price = float(v.get("price") or rec.get("close") or 0)
        entry = float(p.get("entry") or p.get("entry_px") or 0)
        pct = (price / entry - 1) * 100 if price and entry else None
        days = None
        if len(d0) == 8:
            try:
                days = (datetime.now() - datetime.strptime(d0, "%Y%m%d")).days
            except ValueError:
                days = None
        rows.append([c, p.get("name", ""), d0, entry, price or "",
                     round(pct, 2) if pct is not None else "",
                     days if days is not None else "",
                     ("" if rec.get("hold_days_left") is None else rec.get("hold_days_left")),
                     _d8(rec.get("sell_date_expected")),
                     status_of(rec), upd0 or now])
    out_rows = rows + [[""] * NCOL]
    for nr in nav_rows:
        out_rows.append((nr + [""] * NCOL)[:NCOL])
    api("PUT", vals, tok, {"valueRange": {"range": f"{sid}!A1:M400",
                                         "values": [[""] * 13 for _ in range(400)]}})
    r = api("PUT", vals, tok, {"valueRange": {"range": f"{sid}!A1:K{len(out_rows)}", "values": out_rows}})
    print(f"{TAB}: {'ok' if r.get('code') == 0 else '失败'}（{len(pos)} 只持仓，净值行 {len(nav_rows)}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
