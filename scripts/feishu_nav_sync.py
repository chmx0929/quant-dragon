#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把「实盘已实现 + 回测基准净值」写到飞书「持仓监控」页签末尾（每日闭环）。

口径分离，绝不混算：
  · 实盘已实现：来自 data/live/v7_fills.jsonl（真实成交，逐笔累乘）；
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

ROOT = Path(__file__).resolve().parents[1]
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
    from scripts.v7_fill import FILLS, _read, _round_trips
    from config import v7 as V7
    trades = [t for t in _round_trips(_read(FILLS))
              if str(t.get('exit_date') or '') >= V7.RULE_EFFECTIVE_DATE]  # P01 起才计入实盘净值
    mult = 1.
    for t in trades:
        mult *= 1 + t["ret_pct"] / 100
    return (mult - 1) * 100, len(trades)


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

    if "net_cum" not in bt or "mdd_net_nav_pct" not in nav:
        print("回测或成本后日净值未生成，跳过净值更新")
        return 2
    nav_rows = [
        ["【净值】实盘已平仓（成交价毛收益）",
         (f"{live_ret:+.2f}%（{n_live} 笔）" if n_live else "尚无 P01 平仓（0 笔）")],
        ["【净值】回测基准",
         f"已平仓净 {bt['net_cum']:+.2f}% / 含期末估值净 {nav['net_cum_pct']:+.2f}% / 成本后日回撤 {nav['mdd_net_nav_pct']:.2f}%"],
    ]
    # 读现有表：保留持仓段（剔除旧【净值】行与尾部空行），净值块重新追加在下方 A/B
    rng = api("GET", vals + "/" + sid + "!A1:L400", tok)
    rows = [[("" if c is None else str(c)) for c in (r + [""] * NCOL)[:NCOL]]
            for r in rng["data"]["valueRange"]["values"]]
    if not any(str(r[0]).strip() == "代码" for r in rows):
        # ★ 2026-12-07：PUT→GET 偶发读旧版 ⇒ 重读；持仓文件确有持仓仍读不到则拒绝写（绝不抹持仓）
        import time as _t
        _t.sleep(0.5)
        rng = api("GET", vals + "/" + sid + "!A1:L400", tok)
        rows = [[("" if c is None else str(c)) for c in (r + [""] * NCOL)[:NCOL]]
                for r in rng["data"]["valueRange"]["values"]]
        try:
            _n = len(json.loads((ROOT / "data" / "live" / "v7_positions.json").read_text(encoding="utf-8")).get("positions") or [])
        except Exception:  # noqa: BLE001
            _n = 0
        if not any(str(r[0]).strip() == "代码" for r in rows) and _n > 0:
            print(f"净值闭环: 拒绝写（读不到持仓段，但 v7_positions.json 有 {_n} 只持仓）", file=sys.stderr)
            return 2
    rows = [r for r in rows if not str(r[0]).startswith(("【净值】", "—— 净值闭环")) and str(r[0]).strip() != "口径"]
    while rows and not any(str(x).strip() for x in rows[-1]):
        rows.pop()
    rows += [[""] * NCOL,
             ["—— 净值闭环（实盘 / 回测；与上方持仓无关，A/B 两列）", ""] + [""] * (NCOL - 2),
             ["口径", "数值"] + [""] * (NCOL - 2)]
    for nr in nav_rows:
        rows.append([nr[0], nr[1]] + [""] * (NCOL - 2))
    api("PUT", vals, tok, {"valueRange": {"range": f"{sid}!A1:L400",
                                         "values": [[""] * NCOL for _ in range(400)]}})
    r = api("PUT", vals, tok, {"valueRange": {"range": f"{sid}!A1:L{len(rows)}", "values": rows}})
    print(f"净值闭环: {'ok' if r.get('code') == 0 else '失败'} | 实盘 {live_ret:+.2f}%（{n_live} 笔） "
          f"| 回测 {nav['net_cum_pct']:+.2f}%（净值回撤 {nav['mdd_net_nav_pct']:.2f}%）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
