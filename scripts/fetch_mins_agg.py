#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""分钟级聚合拉取：每只股票每天算「开盘到 10:00 / 10:30 的量价特征」，压缩存储。

输出 data/mins/agg5_<start>_<end>.pkl：
  {date: {code: {"v10": 前10:00成交量, "v1030": ..., "vfull": 全天量, "amt_full",
                  "o": 开盘, "c10": 10:00价, "c1030": ..., "c": 收盘, "hi","lo",
                  "vwap10": 10:00前VWAP}}}
限额：Tushare 单次 8000 行（约 164 个交易日 / 5min），按 150 天分块。
"""
from __future__ import annotations
import argparse, pickle, re, sys, time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
OUTDIR = ROOT / "data" / "mins"


def trading_days(start: str, end: str):
    from scripts.backtest_ab_tx import _pro
    pro = _pro()
    cal = pro.trade_cal(exchange="SSE", start_date=start, end_date=end)
    return sorted(str(r["cal_date"]) for _, r in cal.iterrows() if int(r["is_open"]) == 1)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="20240102")
    ap.add_argument("--end", default=None)
    ap.add_argument("--top", type=int, default=100, help="按成交额取前 N 只")
    ap.add_argument("--universe", default="top", choices=("top", "mainboard"))
    ap.add_argument("--chunk", type=int, default=150)
    ap.add_argument("--sleep", type=float, default=0.02)
    a = ap.parse_args()
    OUTDIR.mkdir(parents=True, exist_ok=True)
    out_fp = OUTDIR / f"agg5_{a.universe}_{a.start}_{a.end}.pkl"
    if out_fp.exists():
        agg = pickle.loads(out_fp.read_bytes())
        done = set(agg.get("_done", []))
    else:
        agg = {"_done": []}
        done = set()

    if a.end is None:
        from datetime import datetime as _dt
        a.end = _dt.now().strftime("%Y%m%d")
    days = trading_days(a.start, a.end)
    print(f"[days] {len(days)} ({days[0]}..{days[-1]})", flush=True)
    # 选股：最近一年成交额最大的 top N
    from scripts.backtest_ab_tx import _pro
    pro = _pro()
    cache = None
    for p in (ROOT / "data" / "backtest" / "cache").glob("marketx_20220104_*.pkl"):
        m = re.fullmatch(r"marketx_20220104_(\d{8})\.pkl", p.name)
        if m and (cache is None or m.group(1) > cache[0]):
            cache = (m.group(1), p)
    mkt = pickle.loads(cache[1].read_bytes())
    last_days = sorted(str(d) for d in mkt)[-60:]
    amt = {}
    for d in last_days:
        for c, q in (mkt.get(d) or {}).items():
            amt[c] = amt.get(c, 0.0) + float(q.get("amount") or 0)
    if a.universe == "mainboard":
        # 全 A 主板：60/00 开头，排除 ST（名称含 ST/退）、科创 688、创业 300、北交（.BJ 后缀全排，含 920 段）
        sb = pro.stock_basic(exchange="", list_status="L", fields="ts_code,name")
        nm = {str(r["ts_code"]): str(r["name"]) for _, r in sb.iterrows()}
        codes = []
        for c in sorted(amt, key=lambda x: -amt[x]):
            if c.endswith(".BJ"):
                continue
            if not (c.startswith("60") or c.startswith("00")):
                continue
            if "ST" in nm.get(c, "") or "退" in nm.get(c, ""):
                continue
            codes.append(c)
        print(f"[universe] 主板非 ST {len(codes)} 只", flush=True)
    else:
        codes = [c for c, _ in sorted(amt.items(), key=lambda x: -x[1]) if not c.endswith(".BJ")][:a.top]
    print(f"[codes] {len(codes)}", flush=True)

    chunks = [days[i:i+a.chunk] for i in range(0, len(days), a.chunk)]
    t0 = time.time()
    for n, c in enumerate(codes, 1):
        if c in done:
            continue
        row = {}
        for ch in chunks:
            s, e = ch[0], ch[-1]
            try:
                df = pro.stk_mins(ts_code=c, freq="5min",
                                  start_date=f"{s[:4]}-{s[4:6]}-{s[6:]} 09:00:00",
                                  end_date=f"{e[:4]}-{e[4:6]}-{e[6:]} 15:00:00")
                time.sleep(a.sleep)
            except Exception as ex:  # noqa: BLE001
                print(f"  {c} {s}-{e} 失败 {type(ex).__name__}", flush=True)
                continue
            if df is None or len(df) == 0:
                continue
            df["d"] = df["trade_time"].str[:10].str.replace("-", "")
            for d, g in df.groupby("d"):
                g = g.sort_values("trade_time")
                vol = g["vol"].astype(float).values
                close = g["close"].astype(float).values
                o = float(g.iloc[0]["open"])
                cum = np.cumsum(vol)
                tm = g["trade_time"].str[11:16].values
                i10 = np.where(tm <= "10:00")[0]
                i1030 = np.where(tm <= "10:30")[0]
                if not len(i10) or not len(i1030):
                    continue
                v10 = float(cum[i10[-1]]); v1030 = float(cum[i1030[-1]])
                row.setdefault(d, {})[c] = {
                    "v10": v10, "v1030": v1030, "vfull": float(cum[-1]),
                    "o": o, "c10": float(close[i10[-1]]), "c1030": float(close[i1030[-1]]),
                    "c": float(close[-1]),
                    "hi": float(g["high"].astype(float).max()),
                    "lo": float(g["low"].astype(float).min()),
                    "amt_full": float(g["amount"].astype(float).sum()) if "amount" in g else np.nan,
                }
        for d, rec in row.items():
            agg.setdefault(d, {}).update(rec)
        done.add(c)
        agg["_done"] = sorted(done)
        if n % 20 == 0 or n == len(codes):
            print(f"  {n}/{len(codes)} 已用 {time.time()-t0:.0f}s", flush=True)
            out_fp.write_bytes(pickle.dumps(agg))
    out_fp.write_bytes(pickle.dumps(agg))
    print(f"[done] {out_fp.name} days={len([k for k in agg if k != '_done'])} codes={len(done)}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
