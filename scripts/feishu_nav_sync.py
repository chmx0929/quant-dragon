#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把「实盘已实现 + 回测基准净值」写到飞书「持仓监控」页签末尾（每日闭环）。

口径分离，绝不混算：
  · 实盘已实现：来自 data/live/trade_log.jsonl（真实成交，逐笔累乘）；
  · 回测基准：reports/v7_base_latest.json（+ 次日开盘卖口径）；
  · 回测净值回撤：reports/v7_nav.json（日频估值，实盘账户看到的口径）。

★ 2026-12-06 修列错位：旧实现把净值行写在 K/L 列，而 K/L 已被
  「卖点状态 / 更新时间」占用 ⇒ 净值数字显示在「更新时间」下。
  现在净值块统一写在**持仓下方 A/B 列**：A=标签，B=数值；且保留持仓段。

运行时机：20:00 主选股末尾（写表之后）。幂等：先剔除旧「【净值】」行再写。
"""
from __future__ import annotations
import json, sys, urllib.request
from pathlib import Path

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
from scripts.feishu_track_sheet import tenant_token  # noqa: E402

TAB = "持仓监控"
NCOL = 12


def api(method, url, tok, body=None):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", "Bearer " + tok)
    req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())


def live_realized() -> tuple[float, int]:
    f = ROOT / "data" / "live" / "trade_log.jsonl"
    if not f.exists():
        return 0.0, 0
    mult, n = 1.0, 0
    for line in f.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            r = json.loads(line)
        except json.JSONDecodeError:
            continue
        ret = r.get("ret_pct")
        if ret is None:
            continue
        mult *= 1 + float(ret) / 100.0
        n += 1
    return (mult - 1) * 100, n


def main() -> int:
    cfg = json.loads((ROOT / "config" / "feishu_sheet.json").read_text(encoding="utf-8"))
    token, tok = cfg["spreadsheet_token"], tenant_token()
    base = "https://open.feishu.cn/open-apis/sheets/v3/spreadsheets/" + token
    meta = api("GET", base + "/sheets/query", tok)
    sid = next(s["sheet_id"] for s in (meta.get("data") or {}).get("sheets") or [] if s.get("title") == TAB)
    vals = "https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/" + token + "/values"

    live_ret, n_live = live_realized()
    bt = {}
    p = ROOT / "reports" / "v7_base_latest.json"
    if p.exists():
        bt = json.loads(p.read_text(encoding="utf-8").replace("NaN", "null"))
    nav = {}
    pn = ROOT / "reports" / "v7_nav.json"
    if pn.exists():
        nav = json.loads(pn.read_text(encoding="utf-8"))

    nav_rows = [
        ["【净值】实盘已实现", f"{live_ret:+.2f}%（{n_live} 笔）"],
        ["【净值】回测基准",
         f"{bt.get('cum', 0):+.2f}% / 已实现回撤 {bt.get('mdd', 0):.2f}% / 净值回撤 {nav.get('mdd_nav_pct', 0):.2f}%"],
    ]
    # 读现有表：保留持仓段（剔除旧【净值】行与尾部空行），净值块重新追加在下方 A/B
    rng = api("GET", vals + "/" + sid + "!A1:L400", tok)
    rows = [[("" if c is None else str(c)) for c in (r + [""] * NCOL)[:NCOL]]
            for r in rng["data"]["valueRange"]["values"]]
    rows = [r for r in rows if not str(r[0]).startswith("【净值】")]
    while rows and not any(str(x).strip() for x in rows[-1]):
        rows.pop()
    rows += [[""] * NCOL]
    for nr in nav_rows:
        rows.append([nr[0], nr[1]] + [""] * (NCOL - 2))
    api("PUT", vals, tok, {"valueRange": {"range": f"{sid}!A1:L400",
                                         "values": [[""] * NCOL for _ in range(400)]}})
    r = api("PUT", vals, tok, {"valueRange": {"range": f"{sid}!A1:L{len(rows)}", "values": rows}})
    print(f"净值闭环: {'ok' if r.get('code') == 0 else '失败'} | 实盘 {live_ret:+.2f}%（{n_live} 笔） "
          f"| 回测 {bt.get('cum', 0):+.2f}%（净值回撤 {nav.get('mdd_nav_pct', 0):.2f}%）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
