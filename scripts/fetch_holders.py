#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""拉取股东户数 stk_holdernumber 与限售解禁 share_float（逐日）。"""
from __future__ import annotations
import argparse, pickle, re, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
OUTDIR = ROOT / "data" / "alt"


def latest_market_cache():
    best = None
    for p in (ROOT / "data" / "backtest" / "cache").glob("marketx_*.pkl"):
        parts = p.stem.split("_")
        if len(parts) == 3:
            best = max(best, ((parts[2], parts[1]), p)) if best else (((parts[2], parts[1])), p)
    return best[1] if best else None


def run(kind: str):
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="20240102")
    ap.add_argument("--end", default=None)
    ap.add_argument("--sleep", type=float, default=0.08)
    a = ap.parse_known_args()[0]
    OUTDIR.mkdir(parents=True, exist_ok=True)
    mkt = pickle.loads(latest_market_cache().read_bytes())
    days = sorted(str(d) for d in mkt if a.start <= str(d) <= (a.end or "99999999"))
    out_fp = OUTDIR / f"{kind}_{days[0]}-{days[-1]}.pkl"
    cache, base = {}, None
    for p in OUTDIR.glob(f"{kind}_*.pkl"):
        m = re.fullmatch(kind + r"_(\d{8})-(\d{8})\.pkl", p.name)
        if m and (base is None or m.group(2) > base[0]):
            base = (m.group(2), p)
    if base and base[1] != out_fp:
        cache = pickle.loads(base[1].read_bytes())
    todo = [d for d in days if d not in cache]
    print(f"[{kind}] 总 {len(days)} 天，待拉 {len(todo)}", flush=True)
    if not todo:
        return
    from scripts.backtest_ab_tx import _pro
    pro = _pro()
    t0 = time.time()
    for i, d in enumerate(todo, 1):
        try:
            if kind == "holdernumber":
                df = pro.stk_holdernumber(ann_date=d)
            else:
                df = pro.share_float(ann_date=d)
        except Exception as e:  # noqa: BLE001
            print(f"  {d} 失败 {type(e).__name__}", flush=True)
            time.sleep(1.0)
            continue
        rec = {}
        for _, r in df.iterrows():
            c = str(r.get("ts_code"))
            try:
                if kind == "holdernumber":
                    rec[c] = {"holder_num": float(r.get("holder_num") or 0)}
                else:
                    rec[c] = {"float_share": float(r.get("float_share") or 0),
                              "ratio": float(r.get("float_ratio") or 0)}
            except (TypeError, ValueError):
                continue
        if not rec:
            continue
        cache[d] = rec
        time.sleep(a.sleep)
        if i % 50 == 0 or i == len(todo):
            print(f"  {i}/{len(todo)} 已用 {time.time()-t0:.0f}s", flush=True)
            out_fp.write_bytes(pickle.dumps(cache))
    out_fp.write_bytes(pickle.dumps(cache))
    print(f"[{kind}] 完成 → {out_fp.name}（{len(cache)} 天）", flush=True)


if __name__ == "__main__":
    run(sys.argv[1] if len(sys.argv) > 1 else "holdernumber")
