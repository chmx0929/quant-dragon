# -*- coding: utf-8 -*-
"""降级留痕 —— 全库唯一的"降级事实"入口（2026-11-02 审计 B4-P1-5）。

为什么需要这个模块
------------------
审计实测：全库 `import logging` 命中 **0 处**，210 处 except 既不 raise 也不写日志；
而唯一的"日志"是 `scripts/daily_panorama.py` 把子进程 stderr **截到末 4000 字符**再打印。
后果：`data/freeze/conflicts.jsonl` 里 56 次冻结拒绝、快照缺票、梯队读取失败……
全部发生过，但没有任何一处能被巡检读到。

设计取舍（为什么不直接上 logging）
--------------------------------
一次性把 200+ 处 `except` 改成 `logging.warning` 会动到每一条软依赖降级路径
（那些"没网也能跑"的能力正是靠它们），回归面积过大。
所以这里只做**增量埋点**：调用方主动 `note()`，没埋的地方行为完全不变。

用法
----
    from datahub.degrade import note
    note("pick._ov", "梯队 overview 读取失败", path=str(p))

落盘：`logs/degrade.jsonl`（每行一条，追加写，永不覆盖）。
巡检：`python -m datahub.degrade --tail 20`
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOG_DIR = ROOT / "logs"
DEGRADE_LOG = LOG_DIR / "degrade.jsonl"


def note(where: str, reason: str, **extra) -> None:
    """记录一次降级事实。

    ★ 本函数**绝不抛异常**：记录失败不能反过来拖垮主流程
      （否则"降级留痕"本身会变成一个新的故障点）。
    """
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        rec = {
            "at": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
            "pid": os.getpid(),
            "where": str(where),
            "reason": str(reason),
        }
        rec.update({k: v for k, v in extra.items()})
        with DEGRADE_LOG.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception as e:  # noqa: BLE001
        # 记录失败绝不能反过来抛：否则"降级留痕"自己成了新的故障点。
        # 但也不许静默（闸门 P2-H 明令禁止裸 pass）⇒ 退化到 stderr 一行。
        try:
            print(f"[degrade] 记录失败（{type(e).__name__}）：{where} / {reason}",
                  file=sys.stderr)
        except Exception:  # noqa: BLE001
            return


def tail(n: int = 20) -> list[dict]:
    """读最近 n 条降级记录（供巡检/排查用）。"""
    if not DEGRADE_LOG.exists():
        return []
    rows = []
    with DEGRADE_LOG.open(encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.strip()
            if line:
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
    return rows[-n:]


def count_today() -> int:
    """今日降级条数（接 daily_guard 的软告警用）。"""
    today = datetime.now().strftime("%Y-%m-%d")
    return sum(1 for r in tail(5000) if str(r.get("at", "")).startswith(today))


def main() -> int:
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    n = int(sys.argv[2]) if len(sys.argv) > 2 and sys.argv[1] == "--tail" else 20
    rows = tail(n)
    print(f"[degrade] {DEGRADE_LOG}  今日 {count_today()} 条 / 最近 {len(rows)} 条")
    for r in rows:
        print(f"  {r.get('at')}  {r.get('where'):<28} {r.get('reason')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
