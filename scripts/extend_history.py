# -*- coding: utf-8 -*-
"""扩独立样本：并行重建更长的全市场行情与涨停缓存。

为什么需要
----------
本地 `marketx` 从 2024-01 开始，样本外仅 22 个月；PIT 池 45 维已到维度上限，
继续加因子无效，真正的瓶颈是独立样本数。本脚本按 4 线程并行拉取
`daily + daily_basic` 与 `limit_list_d`，生成与 `backtest_ab_tx.load_market`
完全同结构的缓存，供 `institutional_model` 直接使用。

产物：
  data/backtest/cache/marketx_<start>_<end>.pkl
  data/backtest/cache/limits_<start>_<end>.pkl

用法：
  python scripts/extend_history.py --years 5          # 从 end 往前 5 年
  python scripts/extend_history.py --start 20220104 --end 20261106
"""
from __future__ import annotations

import argparse
import pickle
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
CACHE = ROOT / "data" / "backtest" / "cache"


def _one_day(pro, d):
    try:
        dl = pro.daily(trade_date=d)
        bs = pro.daily_basic(trade_date=d, fields="ts_code,turnover_rate,circ_mv")
    except Exception as e:  # noqa: BLE001
        return d, None, f"{type(e).__name__}: {str(e)[:60]}"
    if dl is None or not len(dl):
        return d, {}, None
    tor = {str(r["ts_code"]): float(r.get("turnover_rate") or 0) for _, r in bs.iterrows()} if bs is not None and len(bs) else {}
    cmv = {str(r["ts_code"]): float(r.get("circ_mv") or 0) for _, r in bs.iterrows()} if bs is not None and len(bs) else {}
    m = {}
    for _, r in dl.iterrows():
        c = str(r["ts_code"])
        m[c] = {"open": float(r["open"]), "high": float(r["high"]),
                "low": float(r["low"]), "close": float(r["close"]),
                "pre_close": float(r.get("pre_close") or 0),
                "pct_chg": float(r.get("pct_chg") or 0),
                "amount": float(r.get("amount") or 0),
                "turnover_rate": tor.get(c, 0.0), "circ_mv": cmv.get(c, 0.0)}
    return d, m, None


def _one_limit(pro, d):
    try:
        df = pro.limit_list_d(trade_date=d, limit_type="U")
        return d, set(str(c) for c in df["ts_code"]) if df is not None and len(df) else set(), None
    except Exception as e:  # noqa: BLE001
        return d, set(), f"{type(e).__name__}: {str(e)[:60]}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default=None)
    ap.add_argument("--end", default=None)
    ap.add_argument("--years", type=int, default=5)
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args()
    import scripts.backtest_plan_portfolio as B
    if a.end is None:
        a.end, _ = B.resolve_trade_date(None)
    if a.start is None:
        y = int(str(a.end)[:4]) - a.years
        a.start = f"{y}0101"
    pro = B.TX._pro()
    cal = pro.trade_cal(exchange="SSE", start_date=a.start, end_date=a.end)
    days = sorted(str(d) for d in cal[cal["is_open"] == 1]["cal_date"])
    print(f"[ext] {a.start}~{a.end}，{len(days)} 个交易日，{a.workers} 线程", flush=True)

    t0 = time.time()
    mkt_path = CACHE / f"marketx_{days[0]}_{days[-1]}.pkl"
    if not mkt_path.exists():
        out, fails = {}, []
        with ThreadPoolExecutor(max_workers=a.workers) as ex:
            for i, (d, m, err) in enumerate(ex.map(lambda x: _one_day(pro, x), days), 1):
                if err:
                    fails.append((d, err))
                elif m:
                    out[d] = m
                if i % 100 == 0:
                    print(f"  行情 {i}/{len(days)}，已用 {time.time()-t0:.0f}s", flush=True)
        CACHE.mkdir(parents=True, exist_ok=True)
        mkt_path.write_bytes(pickle.dumps(out))
        mkt_path.with_suffix(".pkl.vintage").write_text(
            datetime.now().isoformat(timespec="seconds"), encoding="utf-8")
        print(f"→ {mkt_path.relative_to(ROOT)}（{len(out)} 天，失败 {len(fails)}）", flush=True)
        if fails[:3]:
            print("  失败样例", fails[:3], flush=True)
    else:
        print(f"行情缓存已存在：{mkt_path.name}", flush=True)

    lim_path = CACHE / f"limits_{days[0]}_{days[-1]}.pkl"
    if not lim_path.exists():
        out, fails = {}, []
        with ThreadPoolExecutor(max_workers=a.workers) as ex:
            for i, (d, s, err) in enumerate(ex.map(lambda x: _one_limit(pro, x), days), 1):
                if err:
                    fails.append((d, err))
                else:
                    out[d] = s
                if i % 200 == 0:
                    print(f"  涨停 {i}/{len(days)}，已用 {time.time()-t0:.0f}s", flush=True)
        lim_path.write_bytes(pickle.dumps(out))
        lim_path.with_suffix(".pkl.vintage").write_text(
            datetime.now().isoformat(timespec="seconds"), encoding="utf-8")
        print(f"→ {lim_path.relative_to(ROOT)}（{len(out)} 天，失败 {len(fails)}）", flush=True)
    else:
        print(f"涨停缓存已存在：{lim_path.name}", flush=True)
    print(f"[ext] 完成，用时 {time.time()-t0:.0f}s", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
