#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""策略失效监控（P1-1，README 长期遗留项）。

背景：分年回测收益逐年衰减（+67.76% → +37.48% → +7.54%），
但没有「实盘表现偏离基线就告警」的机制。本脚本补上这一层。

数据源：`data/live/pick_ledger.jsonl`（实盘台账，信号→成交→退出→收益）。
判据（与回测基线同源）：
  - 回测胜率 ≈ 71.2%、单笔均 ≈ +10.2%（tp6/stop12/120 + small 取票）
  - 若**已退出 ≥ 20 笔** 且（胜率 < 50% 或 单笔均 < +2%）⇒ 告警
  - 样本不足 20 笔 ⇒ 只打印现状，不判（避免小样本误报）

退出码：0=健康/样本不足，4=触发告警（便于心跳/定时任务捕捉）。
"""
import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LEDGER = ROOT / "data" / "live" / "pick_ledger.jsonl"

# 基线（回测定稿：tp6/stop12/120 + small，README §26.1 / plangeom）
BASELINE_WIN = 71.2
BASELINE_AVG = 10.2
MIN_CLOSED = 20          # 少于该笔数不做统计判定
ALERT_WIN = 50.0         # 胜率低于此告警
ALERT_AVG = 2.0          # 单笔均收益低于此告警


def main() -> int:
    if not LEDGER.exists():
        print(f"[health] 无台账 {LEDGER}，跳过失效监控", file=sys.stderr)
        return 0

    rows = [json.loads(l) for l in LEDGER.read_text(encoding="utf-8").splitlines()
            if l.strip()]
    closed = [r for r in rows if r.get("exit_px") is not None and r.get("ret") is not None]
    open_ = [r for r in rows if r.get("fill_px") is not None and r.get("exit_px") is None]
    not_filled = [r for r in rows if r.get("fill_px") is None]

    print(f"[health] 台账 {len(rows)} 笔：已退出 {len(closed)} / 持仓 {len(open_)} / "
          f"未成交 {len(not_filled)}", file=sys.stderr)

    if len(closed) < MIN_CLOSED:
        print(f"[health] 已退出 {len(closed)} 笔 < {MIN_CLOSED}，样本不足，暂不判（防小样本误报）",
              file=sys.stderr)
        if closed:
            rets = [r["ret"] for r in closed]
            print(f"[health] 目前：均值 {statistics.fmean(rets):+.2f}% / "
                  f"胜率 {sum(1 for x in rets if x > 0) / len(rets) * 100:.1f}%",
                  file=sys.stderr)
        return 0

    rets = [r["ret"] for r in closed]
    win = sum(1 for x in rets if x > 0) / len(rets) * 100
    avg = statistics.fmean(rets)
    flag = win < ALERT_WIN or avg < ALERT_AVG
    print(f"[health] 已退出 {len(closed)} 笔：胜率 {win:.1f}%（基线 {BASELINE_WIN}%）、"
          f"单笔均 {avg:+.2f}%（基线 {BASELINE_AVG:+.1f}%）"
          + ("  ⚠ **偏离基线，疑似失效**" if flag else "  ✓ 正常"),
          file=sys.stderr)
    return 4 if flag else 0


if __name__ == "__main__":
    sys.exit(main())
