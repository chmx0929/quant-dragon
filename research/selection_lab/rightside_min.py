#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""右侧 + 分钟级买点（VWAP / 破位不买）回测，与「低吸+破位不买」同口径对比。

右侧池（T 日收盘）：总市值>=100亿、close>MA5>MA10>MA20、MA20 上行、
  close>MA25 且 MA25 上行、涨幅 2%~9.5%、成交额>1.3×前5日均额、非涨停
选股：成交额放大倍数第一
入场（T+1）：
  B1 开盘价
  B2 10:30 前回踩 VWAP（否则 10:30 价）
  B3 同 B2，且 10:30 时若个股跌破开盘价 1% 则放弃
出场：T+2 开盘；相对上证超额；含成本
窗口：2025-01 ~ 2026-11
输出：research/selection_lab/rightside_min.json
"""
from __future__ import annotations
import json, pickle, re, sys, time
from pathlib import Path
import numpy as np

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
CACHE = ROOT / "data/backtest/cache/marketx_20220104_20261127.pkl"
OUT = ROOT / "research/selection_lab/rightside_min.json"
COST = 0.0026


def load_basic():
    best = None
    for p in (ROOT / "data" / "alt").glob("basic_*.pkl"):
        m = re.fullmatch(r"basic_(\d{8})-(\d{8})\.pkl", p.name)
        if m and (best is None or m.group(2) > best[0]):
            best = (m.group(2), p)
    return pickle.loads(best[1].read_bytes()) if best else {}


def main() -> int:
    mkt = {str(k): v for k, v in pickle.loads(CACHE.read_bytes()).items()}
    basic = load_basic()
    days = sorted(mkt)
    di = {d: i for i, d in enumerate(days)}
    import scripts.backtest_plan_portfolio as B
    pro = B.TX._pro()
    idx = pro.index_daily(ts_code="000001.SH", start_date=days[0], end_date=days[-1]).sort_values("trade_date")
    iopen = {str(r["trade_date"]): float(r["open"]) for _, r in idx.iterrows()}

    sig = []
    for i in range(60, len(days)-3):
        d = days[i]
        if d < "20250101":
            continue
        q = mkt.get(d) or {}
        bd = basic.get(d) or {}
        best = None
        for c, bar in q.items():
            b = bd.get(c) or {}
            mv = float(b.get("total_mv") or 0) * 1e4
            if mv < 1e10:
                continue
            try:
                pct = float(bar.get("pct_chg") or 0)
            except (TypeError, ValueError):
                continue
            if not (2.0 < pct < 9.5):
                continue
            closes = []
            highs = []
            okc = True
            for k in range(i-29, i+1):
                qq = (mkt.get(days[k]) or {}).get(c)
                if not qq:
                    okc = False
                    break
                closes.append(float(qq["close"])); highs.append(float(qq["high"]))
            if not okc:
                continue
            ma5 = np.mean(closes[-5:]); ma10 = np.mean(closes[-10:]); ma20 = np.mean(closes[-20:])
            ma20p = np.mean(closes[-25:-5]); ma25 = np.mean(closes[-25:]); ma25p = np.mean(closes[-30:-5])
            if not (closes[-1] > ma5 > ma10 > ma20 and ma20 > ma20p):
                continue
            if not (closes[-1] > ma25 and ma25 > ma25p):
                continue
            amts = [float(((mkt.get(days[k]) or {}).get(c) or {}).get("amount") or 0) for k in range(i-5, i)]
            a_today = float(bar.get("amount") or 0) * 1000.0     # 千元 → 元
            amts = [x * 1000.0 for x in amts]
            if not amts or a_today <= 1.3*np.mean(amts) or a_today <= 2e8:
                continue
            ratio = a_today/max(np.mean(amts), 1e-9)
            if best is None or ratio > best[0]:
                best = (ratio, c)
        if best:
            sig.append((d, best[1], i))
    print(f"[signals] {len(sig)}")

    rows = []
    for n, (sd, code, i) in enumerate(sig, 1):
        if i + 2 >= len(days):
            continue
        ed, xd = days[i+1], days[i+2]
        q0 = (mkt.get(ed) or {}).get(code); q1 = (mkt.get(xd) or {}).get(code)
        if not q0 or not q1:
            continue
        e_open = float(q0["open"]); exitp = float(q1["open"])
        if e_open <= 0 or exitp <= 0:
            continue
        ir = iopen[xd]/iopen[ed] - 1
        rec = {"date": sd, "code": code, "ex_open": exitp/e_open - 1 - COST - ir}
        try:
            bars = pro.stk_mins(ts_code=code, freq="5min",
                                start_date=f"{ed[:4]}-{ed[4:6]}-{ed[6:]} 09:30:00",
                                end_date=f"{ed[:4]}-{ed[4:6]}-{ed[6:]} 15:00:00")
            time.sleep(0.05)
        except Exception:  # noqa: BLE001
            bars = None
        if bars is not None and len(bars):
            bars = bars.sort_values("trade_time")
            cut = bars[bars["trade_time"] <= f"{ed[:4]}-{ed[4:6]}-{ed[6:]} 10:30:00"]
            if len(cut):
                vol = cut["vol"].astype(float).values
                cl = cut["close"].astype(float).values
                lo = cut["low"].astype(float).values
                vwap = float((cl*vol).sum()/vol.sum()) if vol.sum() > 0 else e_open
                p1030 = float(cl[-1])
                hit = next((float(cl[k]) for k in range(len(cut)) if lo[k] <= vwap), None)
                entry_v = hit if (hit and hit > 0) else p1030
                rec["ex_vwap"] = exitp/entry_v - 1 - COST - ir
                rec["ex_vwap_skip"] = (None if p1030 < e_open*0.99 else rec["ex_vwap"])
        rows.append(rec)
        if n % 25 == 0:
            print(f"  {n}/{len(sig)}", flush=True)

    res = {}
    for key in ("ex_open", "ex_vwap", "ex_vwap_skip"):
        v = np.array([r[key] for r in rows if r.get(key) is not None])
        if len(v):
            res[key] = {"n": len(v), "ex_win": round(float((v > 0).mean()*100), 1),
                        "ex_mean": round(float(v.mean()*100), 3),
                        "cum": round(float((1+v/3).prod()-1)*100, 2)}
    OUT.write_text(json.dumps({"generated_at": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
                               "results": res, "rows": rows}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=1))
    print("OK", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
