#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""拉取逐日全市场 alt 面板：筹码(cyq_perf) / 两融(margin_detail)。

输出 data/alt/cyq_<start>-<end>.pkl、margin_<start>-<end>.pkl
结构：{date: {code: {...字段}}}，增量（已有日期跳过），单日行数不足则跳过该日。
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

PROBE = {
    "cyq": ("cyq_perf", "cyq", ("winner_rate", "cost_50pct", "cost_85pct", "cost_15pct",
                                "cost_95pct", "cost_5pct", "weight_avg")),
    "margin": ("margin_detail", "margin", ("rzye", "rqye", "rzmre", "rzche", "rzrqye", "rqyl")),
}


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
    ap.add_argument("--dataset", choices=("cyq", "margin"), required=True)
    ap.add_argument("--start", default=None)
    ap.add_argument("--end", default=None)
    ap.add_argument("--sleep", type=float, default=0.10)
    a = ap.parse_args()
    OUTDIR.mkdir(parents=True, exist_ok=True)
    mkt_path = latest_market_cache()
    mkt = pickle.loads(mkt_path.read_bytes())
    if not a.start:
        a.start = min(str(x) for x in mkt)
    days = sorted(d for d in mkt if a.start <= d <= (a.end or "99999999"))
    out_fp = OUTDIR / f"{a.dataset}_{days[0]}-{days[-1]}.pkl"
    cache = {}
    base = None
    for p in OUTDIR.glob(f"{a.dataset}_*.pkl"):
        m = re.fullmatch(a.dataset + r"_(\d{8})-(\d{8})\.pkl", p.name)
        if m and (base is None or m.group(2) > base[0]):
            base = (m.group(2), p)
    if base and base[1] != out_fp:
        cache = pickle.loads(base[1].read_bytes())
        print(f"[{a.dataset}] 增量基线 {base[1].name}（{len(cache)} 天）", flush=True)
    todo = [d for d in days if d not in cache]
    print(f"[{a.dataset}] 总 {len(days)} 天，待拉 {len(todo)}", flush=True)
    if not todo:
        return 0
    from scripts.backtest_ab_tx import _pro
    pro = _pro()
    api, _, cols = PROBE[a.dataset]
    fn = getattr(pro, api)
    t0 = time.time()
    skipped = 0
    for i, d in enumerate(todo, 1):
        try:
            df = fn(trade_date=d)
        except Exception as e:  # noqa: BLE001
            print(f"  {d} 失败 {type(e).__name__}", flush=True)
            time.sleep(1.0)
            continue
        rec = {}
        for _, r in df.iterrows():
            code = str(r["ts_code"])
            item = {}
            for c in cols:
                v = r.get(c)
                try:
                    item[c] = float(v) if v is not None and v == v else None
                except (TypeError, ValueError):
                    item[c] = None
            rec[code] = item
        if len(rec) < MIN_ROWS:
            skipped += 1
            print(f"  {d} 仅 {len(rec)} 行 < {MIN_ROWS}，跳过", flush=True)
            continue
        cache[d] = rec
        time.sleep(a.sleep)
        if i % 20 == 0 or i == len(todo):
            el = time.time() - t0
            print(f"  {i}/{len(todo)} 已用 {el:.0f}s 预计剩余 {el/i*(len(todo)-i):.0f}s", flush=True)
            out_fp.write_bytes(pickle.dumps(cache))
    out_fp.write_bytes(pickle.dumps(cache))
    print(f"[{a.dataset}] 完成 → {out_fp.name}（{len(cache)} 天，跳过 {skipped}）", flush=True)
    return 1 if skipped > len(todo) // 3 else 0


if __name__ == "__main__":
    sys.exit(main())
