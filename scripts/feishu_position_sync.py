#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""切换前归档工具。原 CLI 已停写。以下为旧版实现说明。

同步 v7 持仓到飞书「持仓监控」页签：现价、涨跌幅、持有天数、还需持有、预计卖出日、卖点状态。

只记价格与涨跌幅，不记股数/金额。
卖点状态与「预计卖出日」均取自收盘权威 reports/exit_v7.json；
更新时间=该状态判定时间（exit_v7.generated_at）。
★ 2026-12-09（F1）：加「还需持有 / 预计卖出日」两列。动机是「持有满 3 日」的真实执行日
  通常是买入后第 4 个交易日开盘，信号暂缓或不能成交时会递延。
  两列都来自 exit_v7 的计算结果，本脚本只负责展示，不在本地重算（避免第二套口径）。
净值块（实盘/回测）由 feishu_nav_sync 写在持仓下方 A/B 列；本脚本保留该块（含重读与本地重建兜底）。
"""
from __future__ import annotations
import argparse, json, sys, time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from scripts.feishu_track_sheet import tenant_token  # noqa: E402
from datahub.realtime import fetch_quotes  # noqa: E402
from scripts.feishu_projects import token as project_token  # noqa: E402

TAB = "持仓监控"
NCOL = 11
HEAD = ["代码", "名称", "买入日", "买入价", "现价", "涨跌%", "持仓交易日", "还需持有",
        "预计卖出日", "卖点状态", "更新时间"]


def _d8(v) -> str:
    """20261214 → 2026-12-14；非 8 位原样返回。"""
    s = str(v or "")
    return f"{s[:4]}-{s[4:6]}-{s[6:]}" if len(s) == 8 and s.isdigit() else s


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


def _nav_rows_from_local():
    from scripts.feishu_nav_sync import nav_rows_from_local
    return nav_rows_from_local(ROOT)


def main() -> int:
    print("旧版独立写表已停用。P01 已归档（2026-12-16），历史回放核验见 python -m online.p01.roles_sheet verify；A21337 使用 scripts/a21337.py。")
    return 2


def _legacy_main() -> int:
    from scripts import feishu_merged as fm
    ap = argparse.ArgumentParser()
    ap.add_argument("--positions", default=str(ROOT / "data" / "live" / "v7_positions.json"))
    a = ap.parse_args()
    pp = Path(a.positions)
    if not pp.exists():
        raise FileNotFoundError(f"缺持仓文件，拒绝把空表同步为已清仓：{pp}")
    pos = json.loads(pp.read_text(encoding="utf-8"))["positions"]
    pos = sorted(pos, key=lambda x: str(x.get("entry_date", "")), reverse=True)
    token, tok = project_token("p01"), tenant_token()
    sid = fm.ensure_tab(token, tok, TAB, index=1)

    def _read_rows():
        return [r for r in fm.read(sid, token, tok, ncol=NCOL) if r]

    cur = _read_rows()

    def _nav_block(rs):
        for i, row in enumerate(rs):
            if str(row[0]).startswith("—— 净值闭环"):
                return [r for r in rs[i:] if any(str(v).strip() for v in r)]
        return [r for r in rs if str(r[0]).startswith("【净值】")]

    nav_rows = _nav_block(cur)
    if not nav_rows:
        time.sleep(0.5)
        nav_rows = _nav_block(_read_rows())
    if not nav_rows:
        nav_rows = _nav_rows_from_local()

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
        days = rec.get("hold_days")
        rows.append([c, p.get("name", ""), d0, entry, price or "",
                     round(pct, 2) if pct is not None else "",
                     days if days is not None else "",
                     ("" if rec.get("hold_days_left") is None else rec.get("hold_days_left")),
                     _d8(rec.get("sell_date_expected")),
                     status_of(rec), upd0 or now])
    out_rows = rows + [[""] * NCOL]
    for nr in nav_rows:
        out_rows.append((nr + [""] * NCOL)[:NCOL])
    ok = fm.write(sid, token, tok, out_rows, ncol=13, nrow=400)
    print(f"{TAB}: {'ok' if ok else '失败'}（{len(pos)} 只持仓，净值行 {len(nav_rows)}）")
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
