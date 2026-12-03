#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""拉取 daily_basic 逐日全市场：{date: {code: {total_mv, circ_mv, turnover, vol_ratio, pe, pb}}}。

total_mv 单位万元。用于「百亿以下不做」等等市值过滤。
输出 data/alt/basic_<start>-<end>.pkl，增量。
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
MIN_ROWS = 1000
COLS = ("total_mv", "circ_mv", "turnover_rate", "volume_ratio", "pe_ttm", "pb")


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
    out_fp = OUTDIR / f"basic_{days[0]}-{days[-1]}.pkl"
    # ★ 2026-12-03 修：基线选择原按「文件名结束日最大」，且排除了 out_fp 自身。
    #   实测两次踩坑：
    #     1) out_fp 已存在（完整历史）时被排除 ⇒ cache={} ⇒ 从 2022 年逐日重拉，
    #        还把好文件覆盖成 100 天半成品；
    #     2) 历史遗留文件命名错误（basic_20261201-20261201.pkl 实际含 1189 天），
    #        按文件名会选到一个「薄/错名」文件。
    #   改为按**文件体积**选覆盖最多的基线（每天约 450KB，完整历史 ~540MB）。
    cands = [p for p in OUTDIR.glob("basic_*.pkl")
             if re.fullmatch(r"basic_(\d{8})-(\d{8})\.pkl", p.name)]
    base = max(cands, key=lambda p: p.stat().st_size) if cands else None
    cache = {}
    if base is not None:
        cache = pickle.loads(base.read_bytes())
        print(f"[basic] 基线 {base.name}（{len(cache)} 天）", flush=True)
    todo = [d for d in days if d not in cache]
    print(f"[basic] 总 {len(days)} 天，待拉 {len(todo)}", flush=True)
    if not todo:
        return 0
    from scripts.backtest_ab_tx import _pro
    pro = _pro()
    t0 = time.time()
    for i, d in enumerate(todo, 1):
        try:
            df = pro.daily_basic(trade_date=d, fields="ts_code,total_mv,circ_mv,turnover_rate,volume_ratio,pe_ttm,pb")
        except Exception as e:  # noqa: BLE001
            print(f"  {d} 失败 {type(e).__name__}", flush=True)
            time.sleep(1.0)
            continue
        rec = {}
        for _, r in df.iterrows():
            code = str(r["ts_code"])
            item = {}
            for c in COLS:
                v = r.get(c)
                try:
                    item[c] = float(v) if v is not None and v == v else None
                except (TypeError, ValueError):
                    item[c] = None
            rec[code] = item
        if len(rec) < MIN_ROWS:
            continue
        cache[d] = rec
        time.sleep(a.sleep)
        if i % 50 == 0 or i == len(todo):
            el = time.time() - t0
            print(f"  {i}/{len(todo)} 已用 {el:.0f}s", flush=True)
            out_fp.write_bytes(pickle.dumps(cache))
    out_fp.write_bytes(pickle.dumps(cache))
    print(f"[basic] 完成 → {out_fp.name}（{len(cache)} 天）", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
