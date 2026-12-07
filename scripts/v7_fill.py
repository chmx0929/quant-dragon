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
import math
import os

from filelock import FileLock
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.v7_reconcile import replay_fills, write_json_atomic  # noqa: E402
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
    _, closed, errors = replay_fills(rows)
    if errors:
        raise ValueError(errors[0]["detail"])
    return closed


def _sync_position(positions: list[dict], affected_code: str) -> None:
    # 未记入流水的其他人工持仓保持原状，由 reconcile 单独提示差异。
    data = json.loads(POS.read_text(encoding="utf-8")) if POS.exists() else {}
    existing = data.get("positions") or []
    sector = next((p.get("sector") for p in existing if p["code"] == affected_code), "") or ""
    data["positions"] = [p for p in existing if p["code"] != affected_code] + [
        {**p, "sector": sector} for p in positions if p["code"] == affected_code]
    data["updated_at"] = datetime.now().isoformat(timespec="seconds")
    write_json_atomic(POS, data)


def broker_times(args):
    """Optional observed broker events. The append timestamp remains a separate field."""
    local = timezone(timedelta(hours=8))
    result = {}
    for key in ("submitted_at", "filled_at", "funds_available_at"):
        raw = getattr(args, key, None)
        if not raw:
            continue
        if "T" not in raw and " " not in raw:
            raise ValueError(f"{key} 需提供日期及时分秒，例如 2026-12-04T09:25:01")
        observed = datetime.fromisoformat(raw)
        observed = observed.replace(tzinfo=local) if observed.tzinfo is None else observed.astimezone(local)
        result[key] = observed
    filled = result.get("filled_at")
    if filled and filled.strftime("%Y%m%d") != args.date:
        raise ValueError("券商成交时间与成交日期不符")
    if result.get("submitted_at") and filled and result["submitted_at"] > filled:
        raise ValueError("订单提交时间晚于成交时间")
    available = result.get("funds_available_at")
    if available and (args.side != "sell" or (filled and available < filled)
                      or available.strftime("%Y%m%d") < args.date):
        raise ValueError("卖款可用时间应来自卖出回报且不得早于成交")
    return {k: v.isoformat() for k, v in result.items()}


def cmd_add(a) -> int:
    if a.side not in ("buy", "sell") or a.shares <= 0 or not math.isfinite(a.price) or a.price <= 0:
        print("[fills] 成交方向、价格或股数无效", file=sys.stderr)
        return 2
    try:
        if datetime.strptime(a.date, "%Y%m%d").strftime("%Y%m%d") != a.date:
            raise ValueError
    except ValueError:
        print("[fills] 成交日期需为 YYYYMMDD", file=sys.stderr)
        return 2
    rec = {"ts": datetime.now().isoformat(timespec="microseconds"), "side": a.side,
           "date": a.date, "code": a.code, "name": a.name or "",
           "price": round(float(a.price), 3), "shares": int(a.shares),
           "amount": round(float(a.price) * int(a.shares), 2),
           "reason": a.reason or "", "note": a.note or ""}
    fill_id = getattr(a, "fill_id", None)
    if fill_id:
        rec["fill_id"] = fill_id
    try:
        rec.update(broker_times(a))
    except ValueError as exc:
        print(f"[fills] {exc}", file=sys.stderr)
        return 2
    FILLS.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(FILLS) + ".lock", timeout=15):
        rows = _read(FILLS)
        duplicate = next((r for r in rows if fill_id and r.get("fill_id") == fill_id), None)
        if duplicate and any(duplicate[k] != rec[k] for k in ("side", "code", "date", "shares", "price")):
            print("[fills] 同一成交编号的成交要素不一致", file=sys.stderr)
            return 2
        if duplicate and any(k in rec and rec[k] != duplicate.get(k) for k in
                             ("submitted_at", "filled_at", "funds_available_at")):
            print("[fills] 同一成交编号时间字段有差异，原流水已保存", file=sys.stderr)
            return 2
        positions, _, errors = replay_fills(rows if duplicate else [*rows, rec])
        if errors:
            print(errors[0]["detail"], file=sys.stderr)
            return 2
        if not a.no_sync and not duplicate and POS.exists():
            file_pos = json.loads(POS.read_text(encoding="utf-8")).get("positions") or []
            previously_open = {lot["code"] for lot in replay_fills(rows)[0]}
            if any(p["code"] == a.code for p in file_pos) and a.code not in previously_open:
                print("[fills] 该股已有人工持仓且缺少历史流水。请先补录历史成交（--no-sync），再对账。", file=sys.stderr)
                return 2
        if not duplicate:
            with FILLS.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                f.flush()
                os.fsync(f.fileno())
        if not a.no_sync:
            _sync_position(positions, a.code)
    print(f"[fills] {a.date} {a.side} {a.code} @{rec['price']} × {rec['shares']}")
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
        net = ((1 + t["ret_pct"] / 100) * (1 - cost) - 1) * 100
        net_sum *= (1 + net / 100)
        print(f"{t['entry_date']:<10}{t['exit_date']:<10}{t['code']:<12}{(t['name'] or ''):<10}"
              f"{float(t['entry']):>8.2f}{float(t['exit']):>8.2f}{t['ret_pct']:>+8.2f}{net:>+9.2f}  "
              f"{(t['reason'] or '')[:40]}")
    rets = [t["ret_pct"] for t in closed]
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
    a1.add_argument("--fill-id", default="", help="券商成交编号，用于重复提交去重")
    a1.add_argument("--submitted-at", help="券商确认的订单提交日期时间；无时区时按北京时间")
    a1.add_argument("--filled-at", help="券商确认的实际成交日期时间")
    a1.add_argument("--funds-available-at", help="卖出后资金实际可用于新委托的日期时间")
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
