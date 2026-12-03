#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""拉取龙虎榜（top_list）逐日全市场：{date: {code: {...}}}。

字段：net_amount（净买入额，元）、amount（成交额）、net_rate（净买占比）、
reason（上榜原因）。输出 data/alt/lhb_<start>-<end>.pkl，增量、单日不足则跳过。
"""
from __future__ import annotations

import argparse
import pickle
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
OUTDIR = ROOT / "data" / "alt"
MIN_ROWS = 10


def latest_market_cache():
    best = None
    for p in (ROOT / "data" / "backtest" / "cache").glob("marketx_*.pkl"):
        parts = p.stem.split("_")
        if len(parts) != 3:
            continue
        key = (parts[2], parts[1])
        if best is None or key > best[0]:
            best = (key, p)
    return best[1] if best else None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default=None)
    ap.add_argument("--end", default=None)
    ap.add_argument("--sleep", type=float, default=0.10)
    a = ap.parse_args()
    OUTDIR.mkdir(parents=True, exist_ok=True)
    mkt = pickle.loads(latest_market_cache().read_bytes())
    if not a.start:
        a.start = min(str(x) for x in mkt)
    days = sorted(str(d) for d in mkt if a.start <= str(d) <= (a.end or "99999999"))
    out_fp = OUTDIR / f"lhb_{days[0]}-{days[-1]}.pkl"
    cache, base = {}, None
    for p in OUTDIR.glob("lhb_*.pkl"):
        m = re.fullmatch(r"lhb_(\d{8})-(\d{8})\.pkl", p.name)
        if m and (base is None or m.group(2) > base[0]):
            base = (m.group(2), p)
    if base and base[1] != out_fp:
        cache = pickle.loads(base[1].read_bytes())
        print(f"[lhb] 增量基线 {base[1].name}（{len(cache)} 天）", flush=True)
    todo = [d for d in days if d not in cache]
    print(f"[lhb] 总 {len(days)} 天，待拉 {len(todo)}", flush=True)
    if not todo:
        return 0
    from scripts.backtest_ab_tx import _pro
    pro = _pro()
    t0 = time.time()
    skipped = 0
    for i, d in enumerate(todo, 1):
        try:
            df = pro.top_list(trade_date=d)
        except Exception as e:  # noqa: BLE001
            print(f"  {d} 失败 {type(e).__name__}", flush=True)
            time.sleep(1.0)
            continue
        rec = {}
        for _, r in df.iterrows():
            code = str(r["ts_code"])
            try:
                net = float(r.get("net_amount") or 0)
                amt = float(r.get("amount") or 0)
                rate = float(r.get("net_rate") or 0)
            except (TypeError, ValueError):
                continue
            rec[code] = {"net": net, "amt": amt, "net_rate": rate,
                         "reason": str(r.get("reason") or "")[:40]}
        if len(rec) < MIN_ROWS:
            skipped += 1
            continue
        cache[d] = rec
        time.sleep(a.sleep)
        if i % 50 == 0 or i == len(todo):
            el = time.time() - t0
            print(f"  {i}/{len(todo)} 已用 {el:.0f}s 预计剩余 {el/i*(len(todo)-i):.0f}s", flush=True)
            out_fp.write_bytes(pickle.dumps(cache))
    out_fp.write_bytes(pickle.dumps(cache))
    print(f"[lhb] 完成 → {out_fp.name}（{len(cache)} 天，跳过 {skipped}）", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
