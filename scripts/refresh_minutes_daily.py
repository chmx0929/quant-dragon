#!/usr/bin/env python3
"""20:00 主任务内的分钟增量刷新。以目标交易日有日线的股票为分母，缺任意一只即尝试补齐。

先检查完整进度，再探测行情是否发布。默认 4 个分片并行，失败分片重试一次。
上游延迟及补数失败只发出 WARN，不阻断主选股。
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from scripts import backfill_minutes as backfill  # noqa: E402

MIN = ROOT / "scripts" / "backfill_minutes.py"
REPORTS = ROOT / "reports"


def latest_day() -> str:
    return backfill.sessions()[0][-1]


def published(day: str) -> bool:
    try:
        from scripts.backtest_ab_tx import _pro

        pro = _pro()
        df = pro.stk_mins(
            ts_code="000001.SZ",
            freq="1min",
            start_date=f"{day[:4]}-{day[4:6]}-{day[6:]} 09:30:00",
            end_date=f"{day[:4]}-{day[4:6]}-{day[6:]} 15:00:00",
        )
        return bool(backfill.complete_days(df, "000001.SZ", [day]))
    except Exception as exc:
        print(f"[minutes] 探测失败 {type(exc).__name__}: {exc}", flush=True)
        return False


def coverage(day: str) -> tuple[int, int]:
    """仅计当日已核实且文件存在的代码，跨不同分片配置去重。旧进度留给补数进程核实。"""
    days, active = backfill.sessions()
    if day not in days:
        return 0, 0
    idx = days.index(day)
    target = {code for code, bits in active.items() if bits[idx] == "1"}
    return len(backfill.covered_codes(day, target)), len(target)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default="")
    ap.add_argument("--shards", type=int, default=4)
    a = ap.parse_args()
    if a.shards < 1:
        ap.error("分片数须为正")
    try:
        day = a.date or latest_day()
        count, total = coverage(day)
    except Exception as exc:
        print(f"[minutes] WARN: 日线或进度读取失败 {exc}", flush=True)
        return 0
    if not total:
        print(f"[minutes] WARN: {day} 缺少日线，未执行补数", flush=True)
        return 0
    if count == total:
        print(f"[minutes] {day} 已覆盖 {count}/{total}，跳过本次拉取", flush=True)
        return 0
    print(f"[minutes] {day} 已覆盖 {count}/{total}，探测行情", flush=True)
    if not published(day):
        print(f"[minutes] WARN: {day} 1min 尚未完整发布，主任务继续", flush=True)
        return 0
    REPORTS.mkdir(parents=True, exist_ok=True)
    procs = []

    def command(index):
        return [
            sys.executable,
            str(MIN),
            "--start",
            day,
            "--end",
            day,
            "--universe",
            "all",
            "--shard",
            f"{index}/{a.shards}",
        ]

    for i in range(a.shards):
        # 错峰启动，避免多个进程同时初始化 Tushare token 文件时偶发空文件竞态。
        if i:
            time.sleep(2.0)
        tag = f"{day}_{i}"
        log = REPORTS / f"_minute_daily_{tag}.log"
        fh = open(log, "w", encoding="utf-8")
        p = subprocess.Popen(command(i), stdout=fh, stderr=subprocess.STDOUT, cwd=ROOT)
        procs.append((i, p, fh, log))
    bad = []
    for i, p, fh, log in procs:
        rc = p.wait()
        fh.close()
        if rc != 0:
            bad.append(i)
        print(f"[minutes] 分片 {i}/{a.shards} rc={rc} log={log.name}", flush=True)
    # 失败分片串行重试一次（token 竞态/瞬时 API 失败）；成功分片不重跑。
    for i in list(bad):
        log = REPORTS / f"_minute_daily_{day}_{i}.log"
        print(f"[minutes] 重试分片 {i}/{a.shards}", flush=True)
        with open(log, "a", encoding="utf-8") as fh:
            r = subprocess.run(command(i), stdout=fh, stderr=subprocess.STDOUT, cwd=ROOT)
        if r.returncode == 0:
            bad.remove(i)
    n, total = coverage(day)
    print(f"[minutes] {day} 覆盖 {n}/{total} 只", flush=True)
    if n < total:
        print(f"[minutes] WARN: 尚有 {total - n} 只不完整", flush=True)
    if bad:
        print(f"[minutes] WARN: 分片失败 {bad}，不影响主选股", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
