#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""上证指数日线本地快照（`data/index/sse_daily.pkl`）的抓取与增量更新。

为什么要有这个脚本
------------------
2026-12-06 审计（P0-3）：回测内核与实盘选股/卖点三处原先**各自**在运行时直调 Tushare
`index_daily`，导致「同一命令、不同时点、不同结果」且断网即失败。现在三处统一读本文件
（`engine/v7_index.load_sse`：本地优先、缺口只补不覆盖）。

本脚本只做一件事：把 `000001.SH` 的日线（close/open/high/low/amount，amount 单位**千元**，
与 Tushare `index_daily` 一致）并进本地 pkl。**只新增/覆盖同一天，不删任何历史行**。

用法：
    python scripts/fetch_sse_daily.py              # 增量到最近交易日
    python scripts/fetch_sse_daily.py --start 20211201 --end 20261231
退出码：0 正常；2 取数失败（本地原文件保持不变）。
"""
from __future__ import annotations

import argparse
import pickle
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
OUT = ROOT / "data" / "index" / "sse_daily.pkl"


def _pro():
    from scripts.backtest_ab_tx import _pro as _p
    return _p()


def fetch(start: str, end: str, pro=None) -> dict:
    pro = pro or _pro()
    df = pro.index_daily(ts_code="000001.SH", start_date=start, end_date=end)
    out = {}
    for _, r in df.iterrows():
        out[str(r["trade_date"])] = {
            "close": float(r["close"]), "open": float(r["open"]),
            "high": float(r["high"]), "low": float(r["low"]),
            "amount": float(r.get("amount") or 0),
        }
    return out


def merge(old: dict, new: dict) -> dict:
    """只覆盖同一天的新值，不删除旧行（历史区间允许供应商修订，但不会被本次抓取清空）。"""
    out = dict(old or {})
    out.update(new or {})
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="20211201", help="起始日（默认 20211201，覆盖回测窗口）")
    ap.add_argument("--end", default="", help="结束日（默认今天）")
    a = ap.parse_args()
    import datetime as _dt
    end = a.end or _dt.date.today().strftime("%Y%m%d")
    old = {}
    if OUT.exists():
        try:
            old = pickle.loads(OUT.read_bytes())
        except Exception as e:  # noqa: BLE001
            print(f"[warn] 本地文件读取失败（{type(e).__name__}），将重建", file=sys.stderr)
            old = {}
    try:
        new = fetch(a.start, end)
    except Exception as e:  # noqa: BLE001
        print(f"[error] 取数失败：{type(e).__name__}: {e}", file=sys.stderr)
        return 2
    if not new:
        print("[error] 取数为空（检查 Tushare 权限/交易日区间）", file=sys.stderr)
        return 2
    merged = merge(old, new)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_bytes(pickle.dumps(merged))
    n_new = len([d for d in new if d not in old])
    print(f"[ok] 上证日线 {len(merged)} 天（本次新增 {n_new}，覆盖 {len(new) - n_new}），"
          f"{min(merged)} ~ {max(merged)} → {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
