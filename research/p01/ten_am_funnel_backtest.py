#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""10:00 漏斗回测：选股池 -> 个股MA -> 板块ETF MA -> 价格 -> 量能N，持有1/2/3日开盘/收盘。

数据：data/mins/agg5_mainboard_20240102_20261127.pkl（5分钟聚合，10:00价/量）
      data/backtest/cache/marketx_*.pkl（日线）、data/adj/adj_factor.pkl
      data/alt/basic_*.pkl（总市值）、data/alt/v7_security_master.pkl（历史ST名称）
      data/etf/industry_etf_qfq_20261204.pkl、research/selection_lab/industry_map.pkl
      artifacts/.../strict/forward/20261215/{risk.npz,bounds.npz}（PIT风险，W口径）
"""
from __future__ import annotations

import argparse
from bisect import bisect_left
from collections import defaultdict
import json
import pickle
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "artifacts/ten_am_funnel_20261216"
AGG_PATH = ROOT / "data/mins/agg5_mainboard_20240102_20261127.pkl"
ETF_PATH = ROOT / "data/etf/industry_etf_qfq_20261204.pkl"
IND_PATH = ROOT / "research/selection_lab/industry_map.pkl"
MASTER_PATH = ROOT / "data/alt/v7_security_master.pkl"
BASIC_PATH = ROOT / "data/alt/basic_20220104-20261130.pkl"
ADJ_PATH = ROOT / "data/adj/adj_factor.pkl"
RISK_DIR = ROOT / "artifacts/p01_business_replacement_20261215/discovery/reviewed/gross/strict/forward/20261215"
RISK_PATH = RISK_DIR / "risk.npz"
BOUNDS_PATH = RISK_DIR / "bounds.npz"
LIMIT_PATH = ROOT / "data/limit/limit_list.pkl"

N_LEVELS = [1.2, 1.3, 1.4, 1.5, 1.6, 1.8, 2.0]
EXITS = [("open", 1, "T+1开盘"), ("open", 2, "T+2开盘"), ("open", 3, "T+3开盘"),
         ("close", 1, "T+1收盘"), ("close", 2, "T+2收盘"), ("close", 3, "T+3收盘")]
CAP_BUCKETS = [("≤50亿", 0.0, 50.0), ("50-100亿", 50.0, 100.0), ("100-300亿", 100.0, 300.0),
               ("300-800亿", 300.0, 800.0), (">800亿", 800.0, 1e12)]
CAP_ORDER = [x[0] for x in CAP_BUCKETS] + ["未分类"]


def cap_bucket(mv):
    if mv is None or not np.isfinite(mv):
        return "未分类"
    for name, lo, hi in CAP_BUCKETS:
        if lo <= mv < hi:
            return name
    return "未分类"


def load_adj():
    raw = pickle.loads(ADJ_PATH.read_bytes())
    out = {}
    for d, items in raw.items():
        out[str(d)] = {str(c): float(f) for c, f in items.items()}
    return out


def load_risk(codes):
    rb = np.load(BOUNDS_PATH, allow_pickle=True)
    rcodes = [str(x) for x in rb["codes"]]
    rdays = [str(x) for x in rb["days"]]
    risk = np.load(RISK_PATH)
    rmap = {c: i for i, c in enumerate(rcodes)}
    cmap = np.array([rmap.get(c, -1) for c in codes], dtype=np.int32)
    return risk["all"], risk["morning"], rdays, cmap


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="20240102")
    ap.add_argument("--end", default="20261127")
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--min-limit-up", type=int, default=0, help="前一交易日大盘涨停家数下限；0=不加")
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    print("[load] agg", flush=True)
    agg = pickle.loads(AGG_PATH.read_bytes())
    agg_days = sorted(k for k in agg if k[:2] == "20" and args.start <= k <= args.end)
    codes = sorted({c for d in agg_days for c in agg[d]})
    n = len(codes)
    cmap = {c: i for i, c in enumerate(codes)}
    print("[load] codes", n, "days", len(agg_days), flush=True)

    print("[load] marketx", flush=True)
    mp = sorted((ROOT / "data/backtest/cache").glob("marketx_20220104_*.pkl"))[-1]
    mkt = pickle.loads(mp.read_bytes())
    mkt_days = sorted(mkt)
    mkt_idx = {d: i for i, d in enumerate(mkt_days)}
    print("[load] marketx days", len(mkt_days), "last", mkt_days[-1], flush=True)

    print("[load] adj/basic/etf/master/risk/limit", flush=True)
    limit_counts = {}
    if args.min_limit_up > 0:
        _lim = pickle.loads(LIMIT_PATH.read_bytes())
        for _d, _rows in _lim.items():
            if _rows:
                limit_counts[str(_d)] = len({str(_r.get("ts_code")) for _r in _rows if str(_r.get("limit", "")) == "U"})
    adj = load_adj()
    basic = pickle.loads(BASIC_PATH.read_bytes())
    etf = pickle.loads(ETF_PATH.read_bytes())
    ind = pickle.loads(IND_PATH.read_bytes())
    master = pickle.loads(MASTER_PATH.read_bytes())
    risk_all, risk_morning, rdays, rmap = load_risk(codes)
    rpos = {d: i for i, d in enumerate(rdays)}

    # matrices for daily prices / adjusted prices
    nd = len(mkt_days)
    close = np.full((nd, n), np.nan, dtype=np.float32)
    open_ = np.full((nd, n), np.nan, dtype=np.float32)
    fac = np.full((nd, n), np.nan, dtype=np.float32)
    for di, d in enumerate(mkt_days):
        row = mkt.get(d) or {}
        ad = adj.get(d) or {}
        for c, j in cmap.items():
            q = row.get(c)
            if q:
                close[di, j] = q.get("close", np.nan)
                open_[di, j] = q.get("open", np.nan)
            if c in ad:
                fac[di, j] = ad[c]
    c_adj = close
    o_adj = open_
    last_adj = np.full(n, np.nan, dtype=np.float32)
    for _di in range(nd - 1, -1, -1):
        _row = fac[_di]
        _m = np.isfinite(_row) & ~np.isfinite(last_adj)
        last_adj[_m] = _row[_m]
    last_adj[~np.isfinite(last_adj)] = 1.0
    print("[calc] MA", flush=True)
    df = pd.DataFrame(c_adj)
    ma7 = df.rolling(7, min_periods=7).mean().to_numpy(np.float32)
    ma28 = df.rolling(28, min_periods=28).mean().to_numpy(np.float32)
    ma56 = df.rolling(56, min_periods=56).mean().to_numpy(np.float32)

    # agg matrices
    nda = len(agg_days)
    v10 = np.full((nda, n), np.nan, dtype=np.float32)
    vfull = np.full((nda, n), np.nan, dtype=np.float32)
    c10 = np.full((nda, n), np.nan, dtype=np.float32)
    amt_full = np.full((nda, n), np.nan, dtype=np.float32)
    for ti, d in enumerate(agg_days):
        for c, q in agg[d].items():
            j = cmap.get(c)
            if j is None:
                continue
            v10[ti, j] = q.get("v10", np.nan)
            vfull[ti, j] = q.get("vfull", np.nan)
            c10[ti, j] = q.get("c10", np.nan)
            amt_full[ti, j] = q.get("amt_full", np.nan)

    # N estimation: prior 5-day 10:00 volume fraction; prior 5-day avg full amount
    frac = np.where((vfull > 0) & (v10 >= 0), v10 / vfull, np.nan)
    avg_amt5 = np.full_like(amt_full, np.nan)
    frac5 = np.full_like(frac, np.nan)
    for ti in range(5, nda):
        avg_amt5[ti] = np.nanmean(amt_full[ti - 5:ti], axis=0)
        frac5[ti] = np.nanmean(frac[ti - 5:ti], axis=0)
    amt10 = v10 * c10
    with np.errstate(invalid="ignore", divide="ignore"):
        Nmat = (amt10 / frac5) / avg_amt5
    Nmat[(frac5 <= 0) | ~np.isfinite(Nmat)] = np.nan
    print("[calc] N ok", int(np.isfinite(Nmat).sum()), flush=True)

    # master ST / list / delist
    mstocks = master["stocks"]
    mnames = master["names"]
    mainboard = np.array([mstocks.get(c, ("", "", ""))[0] == "主板" for c in codes], dtype=bool)
    list_date = np.array([mstocks.get(c, ("", "", ""))[1] or "" for c in codes])
    delist_date = np.array([mstocks.get(c, ("", "", ""))[2] or "" for c in codes])
    st_arr = np.zeros((nda, n), dtype=bool)
    for j, c in enumerate(codes):
        for start, end, name in mnames.get(c, []):
            if ("ST" in str(name).upper()) or ("退" in str(name)):
                lo = bisect_left(agg_days, str(start))
                hi = nda if not end else bisect_left(agg_days, str(end) + "~")
                if end:
                    hi = bisect_left(agg_days, str(end)) + 1
                if hi > lo:
                    st_arr[lo:hi, j] = True

    # industry -> ETF map
    inds = sorted(etf)
    indidx = {x: i for i, x in enumerate(inds)}
    code_ind = np.array([indidx.get(ind.get(c), -1) for c in codes], dtype=np.int32)
    sect_ok = np.zeros((nda, len(inds)), dtype=bool)
    etf_names = {}
    for k in inds:
        v = etf[k]
        dates = [str(x) for x in v["dates"]]
        cl = np.asarray(v["close"], dtype=float)
        e7 = pd.Series(cl).rolling(7, min_periods=7).mean().to_numpy()
        e28 = pd.Series(cl).rolling(28, min_periods=28).mean().to_numpy()
        e56 = pd.Series(cl).rolling(56, min_periods=56).mean().to_numpy()
        dpos = {d: i for i, d in enumerate(dates)}
        etf_names[k] = (v["code"], v["name"])
        ki = indidx[k]
        for ti, d in enumerate(agg_days):
            p = dpos.get(prev_day(mkt_days, d))
            if p is not None and np.isfinite(e7[p]) and np.isfinite(e28[p]) and np.isfinite(e56[p]):
                sect_ok[ti, ki] = bool(e7[p] > e28[p] > e56[p])

    # market cap (T-1, total_mv in 万元 -> 亿元)
    mcap = np.full((nda, n), np.nan, dtype=np.float32)
    for ti, d in enumerate(agg_days):
        pd_ = prev_day(mkt_days, d)
        b = basic.get(pd_)
        row = mkt.get(pd_) or {}
        if b:
            for c, j in cmap.items():
                q = b.get(c)
                if q and q.get("total_mv"):
                    mcap[ti, j] = float(q["total_mv"]) / 1e4
                elif c in row and row[c].get("circ_mv"):
                    mcap[ti, j] = float(row[c]["circ_mv"]) / 1e4
        else:
            for c, j in cmap.items():
                if c in row and row[c].get("circ_mv"):
                    mcap[ti, j] = float(row[c]["circ_mv"]) / 1e4

    # risk as-of: T-1 close risk + T morning risk
    risk_excl = np.zeros((nda, n), dtype=bool)
    for ti, d in enumerate(agg_days):
        t = rpos.get(d)
        tp = rpos.get(prev_day(mkt_days, d))
        if t is None:
            continue
        rrr = risk_morning[t].copy()
        if tp is not None:
            rrr = rrr | risk_all[tp]
        valid = rmap >= 0
        risk_excl[ti, valid] = rrr[rmap[valid]]

    # daily loop: funnel counts + signals
    funnel_daily = []
    sigs = []
    gate_days = 0
    for ti, d in enumerate(agg_days):
        di = mkt_idx.get(d)
        pdi = mkt_idx.get(prev_day(mkt_days, d))
        if di is None or pdi is None:
            continue
        base = (np.isfinite(vfull[ti]) & (vfull[ti] > 0) & mainboard
                & (list_date <= d) & ((delist_date == "") | (delist_date > d))
                & (~st_arr[ti]) & (~risk_excl[ti]))
        stock_ok = (base & np.isfinite(ma7[pdi]) & np.isfinite(ma56[pdi])
                    & (ma7[pdi] > ma28[pdi]) & (ma28[pdi] > ma56[pdi]))
        sec_ok = stock_ok.copy()
        sec_ok &= (code_ind >= 0)
        valid_ind = code_ind >= 0
        sec_ok[valid_ind] &= sect_ok[ti, code_ind[valid_ind]]
        price_ok = (sec_ok & np.isfinite(c_adj[pdi]) & (c_adj[pdi] < ma7[pdi])
                    & np.isfinite(c10[ti]) & np.isfinite(fac[di]))
        c10_adj = c10[ti] * fac[di] / last_adj
        price_ok &= (c10_adj > ma7[pdi])
        prev_d = prev_day(mkt_days, d)
        lu_prev = limit_counts.get(prev_d)
        gate_ok = True
        if args.min_limit_up > 0:
            gate_ok = lu_prev is not None and lu_prev >= args.min_limit_up
        if gate_ok:
            gate_days += 1
        nn = Nmat[ti]
        row = dict(date=d, base=int(base.sum()), stock=int(stock_ok.sum()),
                   sector=int(sec_ok.sum()), price=int(price_ok.sum()))
        for lv in N_LEVELS:
            vol_ok = price_ok & np.isfinite(nn) & (nn >= lv)
            mkt_ok = vol_ok if gate_ok else np.zeros_like(vol_ok)
            row["vol_" + str(lv)] = int(vol_ok.sum())
            row["mkt_" + str(lv)] = int(mkt_ok.sum())
            funnel_daily.append(dict(date=d, N_min=lv, base=row["base"], stock=row["stock"],
                                     sector=row["sector"], price=row["price"], volume=row["vol_" + str(lv)],
                                     market=row["mkt_" + str(lv)]))
            if lv != N_LEVELS[0]:
                continue
            for j in np.flatnonzero(mkt_ok):
                c = codes[j]
                mv = float(mcap[ti, j]) if np.isfinite(mcap[ti, j]) else None
                k = int(code_ind[j])
                sigs.append(dict(date=d, code=c, industry=(ind.get(c) or ""),
                                 etf=(etf_names.get(inds[k], ("", ""))[0] if k >= 0 else ""),
                                 cap_bucket=cap_bucket(mv), total_mv=mv,
                                 N=float(nn[j]), c10=float(c10[ti, j]),
                                 entry_adj=float(c10_adj[j]), ma7=float(ma7[pdi, j]),
                                 close_prev=float(c_adj[pdi, j]),
                                 prev_limit_up=(int(lu_prev) if lu_prev is not None else None)))
        funnel_daily.append(dict(date=d, N_min=0, base=row["base"], stock=row["stock"],
                                 sector=row["sector"], price=row["price"], volume=0, market=0))
    print("[calc] signals", len(sigs), flush=True)

    # attach exit returns
    trades = []
    for s in sigs:
        ti = mkt_idx.get(s["date"])
        if ti is None:
            continue
        entry = s["entry_adj"]
        if not np.isfinite(entry) or entry <= 0:
            continue
        for kind, h, label in EXITS:
            xi = ti + h
            if xi >= len(mkt_days):
                continue
            if kind == "open":
                ex = o_adj[xi, cmap[s["code"]]]
            else:
                ex = c_adj[xi, cmap[s["code"]]]
            if not np.isfinite(ex) or ex <= 0:
                continue
            # daily path
            path = []
            ok = True
            for k in range(0, h + 1):
                di = ti + k
                j = cmap[s["code"]]
                if k == 0:
                    px = c_adj[di, j]
                    if not np.isfinite(px):
                        ok = False
                        break
                    r = px / entry - 1.0
                elif k < h or kind == "close":
                    px = c_adj[di, j]
                    prev = c_adj[di - 1, j]
                    if not (np.isfinite(px) and np.isfinite(prev) and prev > 0):
                        ok = False
                        break
                    r = px / prev - 1.0
                else:
                    px = o_adj[di, j]
                    prev = c_adj[di - 1, j]
                    if not (np.isfinite(px) and np.isfinite(prev) and prev > 0):
                        ok = False
                        break
                    r = px / prev - 1.0
                path.append((mkt_days[di], float(r)))
            if not ok:
                continue
            trades.append(dict(s, exit=label, kind=kind, h=h, ret=float(ex / entry - 1.0),
                               path=path))
    print("[calc] trades", len(trades), flush=True)

    # evaluation
    def summarize(sub):
        if not sub:
            return dict(n=0, days=0, win_rate=np.nan, avg_ret=np.nan, median_ret=np.nan,
                        port_cum=np.nan, port_mdd=np.nan, avg_win=np.nan, avg_loss=np.nan)
        rets = np.array([t["ret"] for t in sub], dtype=float)
        cohort = defaultdict(lambda: defaultdict(list))
        for t in sub:
            for d, r in t["path"]:
                cohort[t["date"]][d].append(r)
        cohort_mean = {c: {d: float(np.mean(v)) for d, v in dd.items()} for c, dd in cohort.items()}
        byday = defaultdict(list)
        for c, dd in cohort_mean.items():
            for d, r in dd.items():
                byday[d].append(r)
        days = sorted(byday)
        pr = np.array([float(np.mean(byday[d])) for d in days])
        nav = np.cumprod(1.0 + pr)
        peak = np.maximum.accumulate(np.concatenate([[1.0], nav]))
        mdd = float(np.max(1.0 - np.concatenate([[1.0], nav]) / peak))
        wins = rets[rets > 0]
        losses = rets[rets <= 0]
        return dict(n=len(sub), days=len({t["date"] for t in sub}),
                    win_rate=float(np.mean(rets > 0)), avg_ret=float(np.mean(rets)),
                    median_ret=float(np.median(rets)),
                    port_cum=float(nav[-1] - 1.0) if len(nav) else 0.0,
                    port_mdd=mdd,
                    avg_win=float(np.mean(wins)) if len(wins) else np.nan,
                    avg_loss=float(np.mean(losses)) if len(losses) else np.nan)

    rows = []
    # overall by N and exit
    for lv in N_LEVELS:
        for kind, h, label in EXITS:
            sub = [t for t in trades if t["N"] >= lv and t["exit"] == label]
            rows.append(dict(scope="all", N_min=lv, exit=label, cap_bucket="all", **summarize(sub)))
    # market cap by N and exit
    for lv in N_LEVELS:
        for cb in CAP_ORDER:
            for kind, h, label in EXITS:
                sub = [t for t in trades if t["N"] >= lv and t["exit"] == label and t["cap_bucket"] == cb]
                rows.append(dict(scope="cap", N_min=lv, exit=label, cap_bucket=cb, **summarize(sub)))
    yrows = []
    for y in (2024, 2025, 2026):
        for lv in N_LEVELS:
            for kind, h, label in EXITS:
                sub = [t for t in trades if t["N"] >= lv and t["exit"] == label and t["date"].startswith(str(y))]
                yrows.append(dict(year=y, scope="all", N_min=lv, exit=label, cap_bucket="all", **summarize(sub)))
            for cb in CAP_ORDER:
                for kind, h, label in EXITS:
                    sub = [t for t in trades if t["N"] >= lv and t["exit"] == label and t["cap_bucket"] == cb and t["date"].startswith(str(y))]
                    yrows.append(dict(year=y, scope="cap", N_min=lv, exit=label, cap_bucket=cb, **summarize(sub)))
    pd.DataFrame(yrows).to_csv(out / "yearly.csv", index=False, encoding="utf-8-sig")
    df_sum = pd.DataFrame(rows)
    df_sum.to_csv(out / "summary.csv", index=False, encoding="utf-8-sig")
    df_fd = pd.DataFrame(funnel_daily)
    df_fd.to_csv(out / "funnel_daily.csv", index=False, encoding="utf-8-sig")
    fs = []
    for lv in [0] + N_LEVELS:
        q = df_fd[df_fd.N_min == lv]
        for col in ["base", "stock", "sector", "price", "volume", "market"]:
            fs.append(dict(N_min=lv, stage=col, total=int(q[col].sum()), avg_per_day=float(q[col].mean())))
    pd.DataFrame(fs).to_csv(out / "funnel_summary.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(sigs).to_csv(out / "signals.csv", index=False, encoding="utf-8-sig")
    meta = dict(start=args.start, end=args.end, days=len(agg_days), codes=n,
                signals=len(sigs), trades=len(trades), N_levels=N_LEVELS,
                exits=[x[2] for x in EXITS], cap_buckets=CAP_ORDER,
                min_limit_up=args.min_limit_up, gate_days=gate_days,
                data=dict(agg=str(AGG_PATH.relative_to(ROOT)), marketx=mp.name,
                          limit="data/limit/limit_list.pkl (U unique ts_code, T-1)"))
    (out / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    pd.DataFrame(rows).to_csv(out / "summary.csv", index=False, encoding="utf-8-sig")
    print("[done]", out, "sigs", len(sigs), "trades", len(trades), flush=True)


def prev_day(days, d):
    i = bisect_left(days, d) - 1
    return days[i] if i >= 0 else ""


if __name__ == "__main__":
    main()
