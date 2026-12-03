#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""拉取涨停板数据（limit_list_d）逐日：{date: {code: {limit_times, fd_amount, first_time, last_time, open_times, up_stat}}}。

用于「首板/连板/封单」类事件研究。增量、单日不足跳过。
"""
from __future__ import annotations
import argparse, pickle, re, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
OUTDIR = ROOT / "data" / "alt"
MIN_ROWS = 5


def latest_market_cache():
    best = None
    for p in (ROOT / "data" / "backtest" / "cache").glob("marketx_*.pkl"):
        parts = p.stem.split("_")
        if len(parts) == 3:
            best = max(best, ((parts[2], parts[1]), p)) if best else (((parts[2], parts[1])), p)
    return best[1] if best else None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="20220104")
    ap.add_argument("--end", default=None)
    ap.add_argument("--sleep", type=float, default=0.10)
    a = ap.parse_args()
    OUTDIR.mkdir(parents=True, exist_ok=True)
    mkt = pickle.loads(latest_market_cache().read_bytes())
    days = sorted(str(d) for d in mkt if a.start <= str(d) <= (a.end or "99999999"))
    out_fp = OUTDIR / f"limits_{days[0]}-{days[-1]}.pkl"
    cache, base = {}, None
    for p in OUTDIR.glob("limits_*.pkl"):
        m = re.fullmatch(r"limits_(\d{8})-(\d{8})\.pkl", p.name)
        if m and (base is None or m.group(2) > base[0]):
            base = (m.group(2), p)
    if base and base[1] != out_fp:
        cache = pickle.loads(base[1].read_bytes())
    todo = [d for d in days if d not in cache]
    print(f"[limits] 总 {len(days)} 天，待拉 {len(todo)}", flush=True)
    if not todo:
        return 0
    from scripts.backtest_ab_tx import _pro
    pro = _pro()
    t0 = time.time()
    for i, d in enumerate(todo, 1):
        try:
            df = pro.limit_list_d(trade_date=d)
        except Exception as e:  # noqa: BLE001
            print(f"  {d} 失败 {type(e).__name__}", flush=True)
            time.sleep(1.0)
            continue
        rec = {}
        for _, r in df.iterrows():
            c = str(r["ts_code"])
            try:
                rec[c] = {"limit_times": int(float(r.get("limit_times") or 1)),
                          "fd_amount": float(r.get("fd_amount") or 0),
                          "open_times": int(float(r.get("open_times") or 0)),
                          "first_time": str(r.get("first_time") or ""),
                          "up_stat": str(r.get("up_stat") or "")}
            except (TypeError, ValueError):
                continue
        if len(rec) < MIN_ROWS:
            continue
        cache[d] = rec
        time.sleep(a.sleep)
        if i % 50 == 0 or i == len(todo):
            el = time.time() - t0
            print(f"  {i}/{len(todo)} 已用 {el:.0f}s", flush=True)
            out_fp.write_bytes(pickle.dumps(cache))
    out_fp.write_bytes(pickle.dumps(cache))
    print(f"[limits] 完成 → {out_fp.name}（{len(cache)} 天）", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
