#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Incremental/resumable update for the Tushare stk_factor_pro panel.

Existing panel: data/backtest/cache/stk_factor_panel.pkl
Per-date raw checkpoint: data/factors/stk_factor/<date>.parquet
Only missing dates are fetched; an interrupted run resumes from raw files.
"""
from __future__ import annotations

import argparse
import json
import pickle
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import numpy as np  # noqa: E402

from scripts.fetch_stk_factor import CACHE, FIELDS, candidate_codes  # noqa: E402

RAW = ROOT / "data" / "factors" / "stk_factor"
RAW.mkdir(parents=True, exist_ok=True)


def audit() -> int:
    if not CACHE.exists():
        print(json.dumps({"error": "无 stk_factor_panel.pkl"})); return 2
    d = pickle.loads(CACHE.read_bytes())
    print(json.dumps({"dates": len(d["dates"]), "last": d["dates"][-1],
                      "codes": len(d["codes"]), "cols": len(d["cols"]),
                      "shape": list(d["mat"].shape),
                      "nan_pct": round(100 * float(np.isnan(d["mat"]).mean()), 3),
                      "raw_files": len(list(RAW.glob("*.parquet")))}, ensure_ascii=False, indent=1))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default=None, help="默认现有最后日期+1")
    ap.add_argument("--end", default=None, help="默认最近交易日")
    ap.add_argument("--sleep", type=float, default=0.2)
    ap.add_argument("--audit", action="store_true")
    a = ap.parse_args()
    if a.audit:
        return audit()
    import scripts.backtest_plan_portfolio as B
    if a.end is None:
        a.end, _ = B.resolve_trade_date(None)
    if not CACHE.exists():
        print("缺 stk_factor_panel.pkl；先跑 scripts/fetch_stk_factor.py 首次全量", file=sys.stderr)
        return 2
    panel = pickle.loads(CACHE.read_bytes())
    dates = [str(x) for x in panel["dates"]]
    codes = [str(x) for x in panel["codes"]]
    cols = [str(x) for x in panel["cols"]]
    mat = panel["mat"]
    start = a.start or (str(int(dates[-1]) + 1) if dates else a.end)
    pro = B.TX._pro()
    cal = pro.trade_cal(exchange="SSE", start_date=start, end_date=a.end)
    new_days = sorted(str(d) for d in cal[cal["is_open"] == 1]["cal_date"])
    missing = [d for d in new_days if d not in set(dates)]
    print(f"[stk] 已有 {len(dates)} 日，待补 {len(missing)} 日 {missing[:10]}", flush=True)
    if not missing:
        print("[stk] 无缺失"); return 0
    # preallocate new matrix
    all_dates = sorted(set(dates) | set(missing))
    out = np.full((len(all_dates), len(codes), len(cols)), np.nan, dtype=np.float32)
    old_pos = {d: i for i, d in enumerate(dates)}
    new_pos = {d: i for i, d in enumerate(all_dates)}
    for d, i in old_pos.items():
        out[new_pos[d]] = mat[i]
    cidx = {c: i for i, c in enumerate(codes)}
    for k, d in enumerate(missing):
        raw_path = RAW / f"{d}.parquet"
        df = None
        if raw_path.exists():
            try:
                import pandas as pd
                df = pd.read_parquet(raw_path)
                print(f"[stk] {d} 用 raw 断点 {len(df)} 行", flush=True)
            except Exception as e:  # noqa: BLE001
                print(f"[stk] raw 不可读 {d}: {type(e).__name__}", flush=True)
        if df is None:
            for attempt in range(3):
                try:
                    df = pro.stk_factor_pro(trade_date=d, fields=",".join(FIELDS))
                    break
                except Exception as e:  # noqa: BLE001
                    print(f"[stk] {d} 第{attempt+1}次失败 {str(e)[:100]}", flush=True)
                    time.sleep(1.5)
            if df is None:
                print(f"[stk] {d} 放弃，保留断点", file=sys.stderr, flush=True)
                continue
            df.to_parquet(raw_path, index=False)
        df = df[df["ts_code"].isin(cidx)]
        idx = df["ts_code"].map(cidx).to_numpy()
        block = df[cols].to_numpy(dtype=np.float32, na_value=np.nan)
        out[new_pos[d], idx, :] = block
        print(f"[stk] {d} 写入 {int(np.isfinite(block).sum())} 个值", flush=True)
        time.sleep(a.sleep)
    payload = {"dates": all_dates, "codes": codes, "cols": cols, "mat": out,
               "source": "stk_factor_pro", "fetched_at": datetime.now().isoformat(timespec="seconds")}
    tmp = CACHE.with_suffix(".pkl.tmp")
    tmp.write_bytes(pickle.dumps(payload))
    tmp.replace(CACHE)
    CACHE.with_suffix(".pkl.vintage").write_text(payload["fetched_at"], encoding="utf-8")
    print(f"[stk] saved {CACHE.name} {out.shape} ({out.nbytes/1e6:.0f} MB)", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
