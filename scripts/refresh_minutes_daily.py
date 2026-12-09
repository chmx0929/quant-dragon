#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""20:00 主任务内的全市场分钟增量刷新（不单独建每日任务）。

设计：
  · 目标日 = 当前行情缓存 marketx_live.pkl 的最新交易日（应等于今天/上一交易日）；
  · 先探测 000001.SZ 的 1min 是否已发布；未发布则只打印 WARN，不拉 5778 只（避免白烧 API）；
  · 已发布则并发 4 个分片运行 backfill_minutes.py --start target --end target --universe all；
  · 已完成的股票按 progress done_end 自动跳过；
  · 本脚本不改变选股/卖点，返回码始终 0（失败/未发布只 WARN，主任务不应因数据源延迟中断）。
"""
from __future__ import annotations
import argparse
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MIN = ROOT / "scripts" / "backfill_minutes.py"
REPORTS = ROOT / "reports"

def latest_day() -> str:
    import pickle
    p = ROOT / "data" / "backtest" / "cache" / "marketx_live.pkl"
    d = pickle.loads(p.read_bytes())
    return max(d)

def published(day: str) -> bool:
    try:
        from scripts.backtest_ab_tx import _pro
        pro = _pro()
        df = pro.stk_mins(ts_code="000001.SZ", freq="1min",
                          start_date=f"{day[:4]}-{day[4:6]}-{day[6:]} 09:30:00",
                          end_date=f"{day[:4]}-{day[4:6]}-{day[6:]} 15:00:00")
        return df is not None and len(df) >= 200
    except Exception as exc:  # noqa: BLE001
        print(f"[minutes] 探测失败 {type(exc).__name__}: {exc}", flush=True)
        return False

def coverage(day: str) -> tuple[int, int]:
    import json
    done = set()
    for p in (ROOT / "data" / "minute").glob("backfill_progress_all_*.json"):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        done.update(c for c, v in d.items() if str(v.get("done_end") or "") >= day)
    return len(done), 0

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default="")
    ap.add_argument("--shards", type=int, default=4)
    a = ap.parse_args()
    day = a.date or latest_day()
    print(f"[minutes] 目标日 {day}（全市场分钟作为 20:00 主数据）", flush=True)
    # 若当日已基本覆盖（>=90% 历史 universe），直接跳过，避免重复调用 5778 次。
    try:
        import json as _json
        _uc = ROOT / "data" / "minute" / "_universe_all.json"
        _total = len(_json.loads(_uc.read_text(encoding="utf-8"))) if _uc.exists() else 0
        _done, _ = coverage(day)
        if _total and _done >= int(_total * 0.9):
            print(f"[minutes] {day} 已覆盖 {_done}/{_total}（>=90%），跳过本次拉取", flush=True)
            return 0
    except Exception as exc:  # noqa: BLE001
        print(f"[minutes] 覆盖检查失败 {type(exc).__name__}: {exc}", flush=True)
    if not published(day):
        print(f"[minutes] WARN: Tushare {day} 1min 尚未发布，跳过本次全市场分钟增量；主任务继续", flush=True)
        return 0
    REPORTS.mkdir(parents=True, exist_ok=True)
    procs = []
    for i in range(a.shards):
        # 错峰启动，避免多个进程同时初始化 Tushare token 文件时偶发空文件竞态。
        if i:
            time.sleep(2.0)
        tag = f"{day}_{i}"
        log = REPORTS / f"_minute_daily_{tag}.log"
        fh = open(log, "w", encoding="utf-8")
        p = subprocess.Popen([sys.executable, str(MIN), "--start", day, "--end", day,
                              "--universe", "all", "--shard", f"{i}/{a.shards}"],
                             stdout=fh, stderr=subprocess.STDOUT, cwd=ROOT)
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
            r = subprocess.run([sys.executable, str(MIN), "--start", day, "--end", day,
                                "--universe", "all", "--shard", f"{i}/{a.shards}"],
                               stdout=fh, stderr=subprocess.STDOUT, cwd=ROOT)
        if r.returncode == 0:
            bad.remove(i)
    n, _ = coverage(day)
    print(f"[minutes] {day} 覆盖 {n} 只（progress done_end >= 目标日）", flush=True)
    if bad:
        print(f"[minutes] WARN: 分片失败 {bad}，不影响主选股", flush=True)
    return 0

if __name__ == "__main__":
    raise SystemExit(main())