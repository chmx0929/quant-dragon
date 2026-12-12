#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""手动维护 v7_positions.json 持仓视图，不补录成交流水。

正式成交登记使用 v7_fill.py。单独修改持仓可能导致 v7_reconcile 对账不一致，阻止新仓。

用法：
  python scripts/v7_position_add.py --add 002371.SZ --name 北方华创 --entry 420.5 --date 20261201 --shares 300
  python scripts/v7_position_add.py --remove 002371.SZ
  python scripts/v7_position_add.py --list
"""
from __future__ import annotations
import argparse, json, sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
FP = ROOT / "data" / "live" / "v7_positions.json"


def load():
    if FP.exists():
        return json.loads(FP.read_text(encoding="utf-8"))
    return {"positions": []}


def save(d):
    FP.parent.mkdir(parents=True, exist_ok=True)
    FP.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--add", default="")
    ap.add_argument("--name", default="")
    ap.add_argument("--entry", type=float, default=0.0)
    ap.add_argument("--date", default="")
    ap.add_argument("--shares", type=int, default=0)
    ap.add_argument("--sector", default="")
    ap.add_argument("--remove", default="")
    ap.add_argument("--list", action="store_true")
    a = ap.parse_args()
    d = load()
    if a.list:
        if not d["positions"]:
            print("当前无持仓")
        for p in d["positions"]:
            print(f"{p.get('name','')}({p['code']}) 成本 {p.get('entry')} 建仓 {p.get('entry_date')} 股数 {p.get('shares')}")
        return 0
    if a.remove:
        n0 = len(d["positions"])
        d["positions"] = [p for p in d["positions"] if p["code"] != a.remove]
        save(d)
        print(f"已移除 {a.remove}（{n0} → {len(d['positions'])}）")
        return 0
    if a.add:
        if not a.entry:
            print("必须提供 --entry 买入价", file=sys.stderr)
            return 2
        d["positions"] = [p for p in d["positions"] if p["code"] != a.add]
        d["positions"].append({"code": a.add, "name": a.name or a.add, "entry": a.entry,
                               "entry_date": a.date or datetime.now().strftime("%Y%m%d"),
                               "shares": a.shares, "sector": a.sector})
        save(d)
        print(f"已记录 {a.name or a.add}({a.add}) 成本 {a.entry}，当前持仓 {len(d['positions'])} 只")
        return 0
    ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
