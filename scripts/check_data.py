#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""日线缓存体检与清洗 —— 一次性补齐历史缓存的数据质量。

背景
----
`datahub/daily_history.py` 的 OHLC 校验是**新增**的：在此之前写入的 487 个
`data/daily/*.json` 可能已经含坏值。这些坏值不会报错，只会让 ATR / 支撑位 /
买区静默偏移。本脚本遍历全部缓存，报告问题并可选地原地修复。

用法
----
  # 只体检，不改任何文件
  E:/anaconda3/python.exe scripts/check_data.py

  # 体检并清洗（原地重写，剔除不合格行）
  E:/anaconda3/python.exe scripts/check_data.py --fix

  # 只看汇总，不逐条打印
  E:/anaconda3/python.exe scripts/check_data.py --quiet

★ 安全：`--fix` 前会自动备份到 `data/daily_backup_<时间戳>/`，
  `--fix` 会剔除坏行但**不会**删除文件。
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config.settings import DAILY_DIR  # noqa: E402
from datahub.daily_history import _qc_reason  # noqa: E402


def scan(fix: bool = False, quiet: bool = False) -> dict:
    files = sorted(DAILY_DIR.glob("*.json"))
    total_files = len(files)
    total_rows = 0
    bad_rows = 0
    bad_files: list[tuple[str, int, int, list[str]]] = []
    reasons: Counter = Counter()
    backup_dir: Path | None = None

    if fix:
        backup_dir = DAILY_DIR.parent / f"daily_backup_{datetime.now():%Y%m%d_%H%M%S}"
        backup_dir.mkdir(parents=True, exist_ok=True)
        print(f"[fix] 备份目录：{backup_dir}", file=sys.stderr)

    for p in files:
        try:
            rows = json.loads(p.read_text(encoding="utf-8"))
        except Exception as e:  # noqa: BLE001
            bad_files.append((p.name, -1, -1, [f"JSON 解析失败: {str(e)[:60]}"]))
            continue
        if not isinstance(rows, list):
            bad_files.append((p.name, -1, -1, ["顶层不是列表"]))
            continue

        total_rows += len(rows)
        # ★ 先按日期升序，索引用于次新股豁免（上市前 5 日不受 ±11% 限制）
        rows_sorted = sorted(rows, key=lambda x: str(x.get("trade_date") or "")
                             if isinstance(x, dict) else "")
        good, local_bad = [], []
        for i, r in enumerate(rows_sorted):
            if not isinstance(r, dict):
                local_bad.append("行不是对象")
                continue
            why = _qc_reason(r, idx=i)
            if why is None:
                good.append(r)
            else:
                local_bad.append(why)
                reasons[why.split("(")[0].strip()] += 1

        if local_bad:
            bad_rows += len(local_bad)
            bad_files.append((p.name, len(rows), len(local_bad),
                              sorted(set(local_bad))[:3]))
            if fix:
                shutil.copy2(p, backup_dir / p.name)
                p.write_text(json.dumps(good, ensure_ascii=False), encoding="utf-8")
                if not quiet:
                    print(f"[fix] {p.name}: 剔除 {len(local_bad)}/{len(rows)} 行",
                          file=sys.stderr)

    return {"total_files": total_files, "total_rows": total_rows,
            "bad_rows": bad_rows, "bad_files": bad_files,
            "reasons": dict(reasons), "backup_dir": backup_dir,
            "fixed": fix}


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--fix", action="store_true", help="清洗并原地重写（会先备份）")
    ap.add_argument("--quiet", action="store_true", help="不逐文件打印")
    args = ap.parse_args()

    r = scan(fix=args.fix, quiet=args.quiet)

    print("=" * 62)
    print(f"日线缓存体检{'（已清洗）' if r['fixed'] else '（只读模式）'}")
    print("=" * 62)
    print(f"扫描文件   {r['total_files']}")
    print(f"总行数     {r['total_rows']:,}")
    if r["bad_rows"]:
        pct = r["bad_rows"] / max(r["total_rows"], 1) * 100
        print(f"脏数据行   {r['bad_rows']:,}  ({pct:.3f}%)")
        print(f"涉及文件   {len(r['bad_files'])}")
        print()
        print("问题分布：")
        for k, v in sorted(r["reasons"].items(), key=lambda x: -x[1]):
            print(f"  {v:>6}  {k}")
        print()
        print("问题文件（最多 20 个）：")
        for name, n, bad, why in r["bad_files"][:20]:
            if n < 0:
                print(f"  {name}: {why[0]}")
            else:
                print(f"  {name}: {bad}/{n} 行 — {'; '.join(why)}")
        if len(r["bad_files"]) > 20:
            print(f"  ... 另有 {len(r['bad_files']) - 20} 个文件")
        if r["fixed"]:
            print()
            print(f"已清洗。备份：{r['backup_dir']}")
        else:
            print()
            print("未做修改。确认无误后加 --fix 清洗。")
    else:
        print("脏数据行   0")
        print()
        print("✓ 全部缓存通过 OHLC 合理性校验。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
