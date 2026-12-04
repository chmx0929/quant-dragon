#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v7 实盘成交台账（append-only JSONL）。**记录真实成交，不参与任何策略计算。**

为什么需要它
------------
2026-12-04 审阅发现：项目有「信号台账」(`data/live/paper_v7.json`) 和「持仓文件」
(`data/live/v7_positions.json`)，但**没有成交台账**。后果是回测与实盘的差异只能靠人回忆：

  · 002947 恒铭达 2026-12-01 买入 47.92 → 12-04 盘中卖出 50.52（+5.43%）；
  · 而回测（窗口止于 12-02）把这笔记成「期末 53.08 / +10.58%」——**浮盈被当成成交**。

没有成交记录，这类差异永远无法量化，`v7_review` 的「实盘 vs 回测」也就无从谈起。

文件
----
`data/live/v7_fills.jsonl`，每行一笔，**只追加**（不修改历史）。字段：
  ts / side(buy|sell) / date / code / name / price / shares / amount / reason / note

用法
----
    # 记买入（实盘成交价，不是推送价）
    python scripts/v7_fill.py add --side buy --code 002947.SZ --name 恒铭达 \
        --date 20261201 --price 47.92 --shares 100 --note 开盘价成交

    # 记卖出（reason 建议直接抄 exit_v7 / check_sell_v7 给的触发原因）
    python scripts/v7_fill.py add --side sell --code 002947.SZ --name 恒铭达 \
        --date 20261204 --price 50.52 --shares 100 --reason "板块「元器件」单日跌 -4.26%"

    # 默认会同时同步 data/live/v7_positions.json（买→加、卖→减），
    # 这样 exit_v7 每次判卖点都有对象可判，不再依赖手工维护持仓文件。
    python scripts/v7_fill.py list                 # 回合表 + 汇总
    python scripts/v7_fill.py list --cost 0.00369  # 扣往返成本后的口径

退出码：0 正常；2 参数/文件错误。
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(r"E:/quant-dragon")
FILLS = ROOT / "data" / "live" / "v7_fills.jsonl"
POS = ROOT / "data" / "live" / "v7_positions.json"


def _read(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out = []
    for i, ln in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        ln = ln.strip()
        if not ln:
            continue
        try:
            out.append(json.loads(ln))
        except json.JSONDecodeError as e:
            raise SystemExit(f"[fills] 第 {i} 行不是合法 JSON：{e}")
    return out


def _round_trips(rows: list[dict]) -> list[dict]:
    """按 FIFO 把 sell 与买入配对。MAX_POS=1 时等价于逐笔配对；多仓也正确。"""
    open_lots: dict[str, list[dict]] = {}
    trips: list[dict] = []
    for r in sorted(rows, key=lambda x: (x.get("date") or "", x.get("ts") or "")):
        c = r.get("code") or ""
        if (r.get("side") or "").lower() == "buy":
            open_lots.setdefault(c, []).append(r)
            continue
        if (r.get("side") or "").lower() != "sell":
            continue
        lots = open_lots.get(c) or []
        if not lots:
            trips.append({"code": c, "name": r.get("name"), "entry_date": "无对应买入",
                          "exit_date": r.get("date"), "entry": None, "exit": r.get("price"),
                          "ret_pct": None, "reason": r.get("reason"), "note": "裸卖（缺买入记录）"})
            continue
        b = lots.pop(0)
        try:
            ret = (float(r["price"]) / float(b["price"]) - 1) * 100
        except (TypeError, ValueError, ZeroDivisionError):
            ret = None
        trips.append({"code": c, "name": b.get("name") or r.get("name"),
                      "entry_date": b.get("date"), "exit_date": r.get("date"),
                      "entry": b.get("price"), "exit": r.get("price"),
                      "shares": r.get("shares") or b.get("shares"),
                      "ret_pct": ret, "reason": r.get("reason"), "note": r.get("note") or ""})
    return trips


def _sync_position(rec: dict) -> str:
    """买卖成交后同步 `data/live/v7_positions.json`，让「台账」与「持仓」同源。

    背景：2026-12-04 之前持仓文件全靠手工维护，12-01 买过恒铭达但文件是空的，
    导致 12-04 的卖点判定没有对象可判。这里把「记一笔成交」和「改持仓」绑成一件事。
    """
    data = {}
    if POS.exists():
        try:
            data = json.loads(POS.read_text(encoding="utf-8")) or {}
        except Exception:  # noqa: BLE001
            data = {}
    pos = data.get("positions") or []
    code = rec["code"]
    if rec["side"] == "buy":
        if any(p.get("code") == code for p in pos):
            return f"持仓已存在 {code}（未重复添加）"
        pos.append({"code": code, "name": rec.get("name") or "", "sector": "",
                    "entry": rec["price"], "entry_date": rec["date"],
                    "shares": rec["shares"]})
        act = f"持仓 +{code}"
    else:
        before = len(pos)
        pos = [p for p in pos if p.get("code") != code]
        act = (f"持仓 -{code}" if len(pos) < before
               else f"持仓里没有 {code}（只记了流水）")
    data["positions"] = pos
    data["updated_at"] = datetime.now().isoformat(timespec="seconds")
    POS.parent.mkdir(parents=True, exist_ok=True)
    POS.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return act


def cmd_add(a) -> int:
    if a.side not in ("buy", "sell"):
        print("[fills] side 必须是 buy 或 sell", file=sys.stderr)
        return 2
    if a.price <= 0:
        print("[fills] price 必须 > 0", file=sys.stderr)
        return 2
    rec = {"ts": datetime.now().isoformat(timespec="seconds"),
           "side": a.side, "date": a.date, "code": a.code, "name": a.name or "",
           "price": round(float(a.price), 3), "shares": int(a.shares),
           "amount": round(float(a.price) * int(a.shares), 2),
           "reason": a.reason or "", "note": a.note or ""}
    FILLS.parent.mkdir(parents=True, exist_ok=True)
    with FILLS.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    msg = f"[fills] + {a.side} {a.code} {a.name or ''} {a.date} @{rec['price']} × {rec['shares']}"
    if not a.no_sync:
        msg += "｜" + _sync_position(rec)
    print(msg + f" → {FILLS.relative_to(ROOT)}")
    return 0


def cmd_list(a) -> int:
    rows = _read(Path(a.file))
    trips = _round_trips(rows)
    closed = [t for t in trips if t.get("ret_pct") is not None]
    if not closed:
        print(f"[fills] {a.file} 里还没有完整的「买入→卖出」回合（共 {len(rows)} 笔流水）")
        return 0
    cost = float(a.cost)
    print(f"{'买入日':<10}{'卖出日':<10}{'代码':<12}{'名称':<10}"
          f"{'买价':>8}{'卖价':>8}{'收益%':>8}{'净收益%':>9}  卖出原因")
    net_sum = 1.0
    for t in closed:
        net = t["ret_pct"] - cost * 100
        net_sum *= (1 + net / 100)
        print(f"{t['entry_date']:<10}{t['exit_date']:<10}{t['code']:<12}{(t['name'] or ''):<10}"
              f"{float(t['entry']):>8.2f}{float(t['exit']):>8.2f}{t['ret_pct']:>+8.2f}{net:>+9.2f}  "
              f"{(t['reason'] or '')[:40]}")
    rets = [t["ret_pct"] for t in closed]
    nets = [r - cost * 100 for r in rets]
    n = len(closed)
    print()
    print(f"回合 {n} 笔｜胜率 {sum(1 for r in rets if r > 0) / n * 100:.1f}%"
          f"｜平均 {sum(rets) / n:+.2f}%｜中位 {sorted(rets)[n // 2]:+.2f}%"
          f"｜累计（复利）{(net_sum - 1) * 100:+.2f}%（已扣 {cost * 100:.3f}% 往返）")
    if a.json:
        print(json.dumps({"n": n, "mean": sum(rets) / n, "win": sum(1 for r in rets if r > 0) / n,
                          "cum_net_pct": (net_sum - 1) * 100, "trips": closed},
                         ensure_ascii=False, indent=1))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="v7 实盘成交台账（append-only）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    a1 = sub.add_parser("add", help="追加一笔成交")
    a1.add_argument("--side", required=True, choices=("buy", "sell"))
    a1.add_argument("--code", required=True)
    a1.add_argument("--name", default="")
    a1.add_argument("--date", required=True, help="成交日 YYYYMMDD")
    a1.add_argument("--price", type=float, required=True, help="**实际成交价**（不是推送价）")
    a1.add_argument("--shares", type=int, required=True)
    a1.add_argument("--reason", default="", help="卖出触发原因（抄 exit_v7 的输出）")
    a1.add_argument("--note", default="")
    a1.add_argument("--no-sync", action="store_true",
                    help="只记流水，不改 v7_positions.json")
    a1.set_defaults(fn=cmd_add)

    a2 = sub.add_parser("list", help="回合表 + 汇总")
    a2.add_argument("--file", default=str(FILLS))
    a2.add_argument("--cost", type=float, default=0.00369, help="往返成本（默认 0.369%%）")
    a2.add_argument("--json", action="store_true")
    a2.set_defaults(fn=cmd_list)

    a = ap.parse_args()
    return a.fn(a)


if __name__ == "__main__":
    raise SystemExit(main())
