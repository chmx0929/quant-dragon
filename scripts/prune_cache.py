#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""回测缓存体检 / 清理 —— `data/backtest/cache/` 的体积治理入口。

为什么需要
----------
2026-10-01 第三轮工程审计实测：该目录 **1.3GB**，其中
`marketx_{start}_{end}.pkl` 单文件 **395MB**（A 股全市场 × 543 交易日 × 9 字段）。
只要回测窗口的 `days[0]/days[-1]` 挪一天，就会**多存一份等大的副本**：

    marketx_20240102_20260929.pkl   395MB
    marketx_20240102_20260930.pkl   395MB    ← 只差一天
    marketx_20251009_20260930.pkl   145MB
    market_{20240102}_{20260929}.pkl 206MB

这些全部是可重建的派生物（`.gitignore` 已声明），删掉后重跑回测即可恢复。

用法
----
  # ① 只看体检与清理计划（**默认不删任何东西**）
  E:/anaconda3/python.exe scripts/prune_cache.py

  # ② 每个窗口族只保留最近 1 份，真正执行删除
  E:/anaconda3/python.exe scripts/prune_cache.py --keep 1 --yes

  # ③ 只清理 marketx 族，保留最近 2 份
  E:/anaconda3/python.exe scripts/prune_cache.py --keep 2 --groups marketx_ --yes

★ 安全约定：默认 dry-run；`--keep 0` 会清空该族全部窗口缓存（需 `--yes`）。
★ `plan_*` / `portfolio_themes_*` 不参与默认清理 —— 它们按**参数**键控、
  单份仅几 MB 且会被几何扫参复用，误删会让扫参白跑一遍。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from quant.backtest import cache as BC  # noqa: E402


def _mb(n: int) -> str:
    return f"{n / 1048576:.1f} MB"


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="回测缓存体检 / 清理（默认 dry-run）")
    ap.add_argument("--keep", type=int, default=1,
                    help="每个窗口族保留最近 N 份（按文件名里的日期；默认 1）")
    ap.add_argument("--groups", default=None,
                    help="逗号分隔的族前缀，默认 marketx_,market_,limits_")
    ap.add_argument("--yes", action="store_true",
                    help="真正执行删除（不加则只打印计划）")
    args = ap.parse_args()

    prefixes = (tuple(x.strip() for x in args.groups.split(",") if x.strip())
                if args.groups else BC.WINDOW_KEYED_PREFIXES)

    rep = BC.cache_report()
    if not rep["exists"]:
        print(f"[cache] 目录不存在：{rep['dir']}", file=sys.stderr)
        return 0

    print(f"[cache] 目录 {rep['dir']}")
    print(f"[cache] 合计 {_mb(rep['total_bytes'])} / {rep['files']} 个文件")
    print("[cache] 按族：")
    for k, v in rep["groups"].items():
        print(f"    {k:<20s} {v['files']:>3d} 个  {_mb(v['bytes']):>12s}")
    print("[cache] 最大的文件：")
    for sz, name in rep["top"]:
        print(f"    {_mb(sz):>12s}  {name}")

    plan = BC.prune_plan(keep=args.keep, prefixes=prefixes)
    print(f"\n[cache] 清理计划（族前缀 {','.join(prefixes)}，每族保留 {args.keep} 份）：")
    tot_del = 0
    for k, v in plan["families"].items():
        tot_del += v["delete_bytes"]
        print(f"    {k:<20s} 共 {v['total']} 份 → 保留 {len(v['keep'])} / 删 {v['delete_n']}"
              f"（{_mb(v['delete_bytes'])}）")
        for n in v["keep"]:
            print(f"        保留  {n}")
        for p in plan["delete"]:
            if BC.group_key(p.name) == k:
                print(f"        待删  {p.name}")
    print(f"[cache] 预计释放 {_mb(tot_del)}")

    if not args.yes:
        print("\n[cache] 这是 dry-run，未删除任何文件。"
              "确认无误后加 `--yes` 执行。")
        return 0

    res = BC.prune_cache(keep=args.keep, prefixes=prefixes, dry_run=False)
    print(f"\n[cache] 已删除 {len(res['deleted'])} 个文件，释放 {_mb(res['freed_bytes'])}")
    rep2 = BC.cache_report()
    print(f"[cache] 清理后合计 {_mb(rep2['total_bytes'])} / {rep2['files']} 个文件")
    return 0


if __name__ == "__main__":
    sys.exit(main())
