#!/usr/bin/env python3
"""A21337 线上入口（迁移阶段一，fail-closed）。

P01 已归档；A21337 生产引擎尚未完成上线验收。本入口在引擎完成前拒绝生成任何计划，
避免任务误发旧策略或空计划。生产化完成后替换实现。
"""
from __future__ import annotations

import argparse
import sys


def main() -> int:
    ap = argparse.ArgumentParser(description="A21337 online entry (migration phase 1)")
    ap.add_argument("action", choices=["run", "push", "schedule"])
    ap.add_argument("--harness", action="store_true")
    ap.add_argument("--date", default="")
    args = ap.parse_args()
    if args.action == "schedule":
        print("A21337：旧 P01 任务已暂停；生产引擎未就绪，当前无自动计划。")
        return 1
    print(
        "A21337 生产引擎尚未完成上线验收，暂停新增；"
        "P01 已归档，禁止回退旧计划。详见 docs/A21337_PRODUCTION.md。"
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
