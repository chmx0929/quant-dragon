#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""20:00 主任务内的辅助/研究数据增量刷新（不单独建每日任务）。

每日只拉最近 10 个交易日（脚本会合并旧缓存），避免每天重拉 2024 以来全历史；
单个失败只 WARN，不阻断主选股。
"""
from __future__ import annotations
import pickle
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPORTS = ROOT / "reports"

def recent_start() -> str:
    p = ROOT / "data" / "backtest" / "cache" / "marketx_live.pkl"
    d = pickle.loads(p.read_bytes())
    days = sorted(str(x) for x in d)
    return days[max(0, len(days) - 10)] if days else "20240102"

STEPS = [
    ("龙虎榜/资金流", ["scripts/backfill_extra.py", "--only", "top,moneyflow"], False),
    ("龙虎榜明细", ["scripts/fetch_alt_lhb.py"], True),
    ("竞价", ["scripts/fetch_auction.py"], False),
    ("THS指数", ["scripts/update_ths_index.py"], False),
    ("龙虎榜机构", ["scripts/fetch_lhb_inst.py", "top_inst"], True),
    ("业绩快报", ["scripts/fetch_lhb_inst.py", "express"], True),
    ("股东户数", ["scripts/fetch_holders.py", "holdernumber"], True),
    ("解禁", ["scripts/fetch_holders.py", "share_float"], True),
    ("公告", ["scripts/fetch_anns.py"], True),
    ("筹码", ["scripts/fetch_alt_daily.py", "--dataset", "cyq"], True),
    ("两融", ["scripts/fetch_alt_daily.py", "--dataset", "margin"], True),
]

def main() -> int:
    REPORTS.mkdir(parents=True, exist_ok=True)
    start = recent_start()
    print(f"[aux] 最近窗口起点 {start}", flush=True)
    results = []
    for name, args, use_start in STEPS:
        log = REPORTS / ("_aux_daily_" + name.replace("/", "_") + ".log")
        cmd = [sys.executable, *[str(ROOT / a) if a.endswith('.py') else a for a in args]]
        if use_start:
            cmd += ["--start", start]
        print(f"[aux] 开始 {name}", flush=True)
        try:
            with open(log, "w", encoding="utf-8") as fh:
                r = subprocess.run(cmd, cwd=ROOT, stdout=fh, stderr=subprocess.STDOUT, timeout=1800)
            ok = r.returncode == 0
            tail = log.read_text(encoding="utf-8", errors="replace").strip().splitlines()[-2:]
            print(f"[aux] {'OK' if ok else 'WARN'} {name} rc={r.returncode} | " + " | ".join(tail), flush=True)
        except Exception as exc:  # noqa: BLE001
            ok = False
            print(f"[aux] WARN {name} {type(exc).__name__}: {exc}", flush=True)
        results.append((name, ok))
    bad = [n for n, ok in results if not ok]
    if bad:
        print(f"[aux] WARN: 未完成 {bad}；主选股继续，运行日志记录", flush=True)
    else:
        print("[aux] 全部辅助数据完成", flush=True)
    return 0

if __name__ == "__main__":
    raise SystemExit(main())