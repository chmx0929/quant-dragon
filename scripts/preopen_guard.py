#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""盘前自愈检查（2026-11-03，对冲客户端调度抖动）。

为什么需要它
-----------
WorkBuddy 的 `LocalAutomationScheduler` 对**日频**自动化做错峰抖动：同一个 08:30 的计划，
实际派发被随机延后。实测（57 次派发，按任务分组）：

    日频任务 e4f5a7e4（09:00）  抖动 0.1 ~ 17.2 分钟，中位 5.9
    日频任务 8c7c5b5e（08:30）  抖动 6.9 / 19.0 分钟
    高频任务 5ad33aa8 / 6cd65db2  抖动 0 ~ 0.5 分钟

⇒ 抖动幅度与「调度频率」相关，且**客户端无配置开关**（settings.json 无相关键）。
   实测 2026-11-03：nextRunAt=08:30，`jitterMs=1138705`（19.26 分钟），08:49 才派发。

对策（两道）：
  1. 主任务提前到 08:05 ⇒ 最坏 08:05+19 ≈ 08:24（已在自动化配置里做了）
  2. 本脚本在 08:25 做一次**幂等检查**：今早若还没有盘前产物，就地补跑；有则立即退出。

判据（不猜、不依赖 as_of 推算）
  `data/live/pick_<as_of>_<HHMM>.json` 中存在**今天修改**且文件名时间在
  [08:00, 09:25] 区间的文件 ⇒ 视为「今早已跑过盘前」。

退出码：0=已有产物/不在窗口（无需动作）；2=补跑成功；3=补跑失败
"""
from __future__ import annotations

import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIVE = ROOT / "data" / "live"
PY = sys.executable
PANORAMA = ROOT / "scripts" / "daily_panorama.py"

WIN_START, WIN_END = "0810", "0925"      # 只在盘前窗口内补跑，避免盘中误跑（盘中必得 0 只）


def _hhmm() -> str:
    return datetime.now().strftime("%H%M")


def preopen_done_today() -> tuple[bool, str]:
    """今早是否已产出盘前选股结果。"""
    today = datetime.now().date()
    for p in sorted(LIVE.glob("pick_*_*.json")):
        try:
            mt = datetime.fromtimestamp(p.stat().st_mtime)
        except OSError:
            continue
        if mt.date() != today:
            continue
        tail = p.stem.rsplit("_", 1)[-1]
        if len(tail) == 4 and tail.isdigit() and "0800" <= tail <= "0925":
            return True, f"{p.name}（{mt:%H:%M} 写入）"
    return False, ""


def main() -> int:
    now = _hhmm()
    done, why = preopen_done_today()
    if done:
        print(f"[guard] 今早已有盘前产物：{why} ⇒ 无需补跑", file=sys.stderr)
        return 0
    if not (WIN_START <= now <= WIN_END):
        print(f"[guard] 当前 {now} 不在补跑窗口 {WIN_START}-{WIN_END} ⇒ 不动", file=sys.stderr)
        return 0
    print(f"[guard] 今早无盘前产物（现在 {now}）⇒ 开始补跑 daily_panorama", file=sys.stderr)
    log = ROOT / "artifacts" / f"guard_{datetime.now():%Y%m%d_%H%M}.out"
    try:
        with log.open("wb") as fh:
            rc = subprocess.call([PY, str(PANORAMA)], stdout=fh, stderr=subprocess.STDOUT,
                                 cwd=str(ROOT))
    except OSError as e:
        print(f"[guard] 补跑启动失败（{type(e).__name__}）", file=sys.stderr)
        return 3
    ok, why2 = preopen_done_today()
    print(f"[guard] 补跑结束 rc={rc}，产物：{why2 or '未检出'}，日志：{log.name}",
          file=sys.stderr)
    return 2 if (rc == 0 and ok) else 3


if __name__ == "__main__":
    sys.exit(main())
