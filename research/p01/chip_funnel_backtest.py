#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""10:00 漏斗 × 筹码分布对照：用个股筹码/板块筹码聚合替代个股MA与ETF MA多头。"""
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
OUT = ROOT / "artifacts/chip_funnel_20261216"
AGG_PATH = ROOT / "data/mins/agg5_mainboard_20240102_20261127.pkl"
ETF_PATH = ROOT / "data/etf/industry_etf_qfq_20261204.pkl"
IND_PATH = ROOT / "research/selection_lab/industry_map.pkl"
MASTER_PATH = ROOT / "data/alt/v7_security_master.pkl"
BASIC_PATH = ROOT / "data/alt/basic_20220104-20261130.pkl"
ADJ_PATH = ROOT / "data/adj/adj_factor.pkl"
CHIP_PATH = ROOT / "data/alt/cyq_20240102-20261127.pkl"
RISK_DIR = ROOT / "artifacts/p01_business_replacement_20261215/discovery/reviewed/gross/strict/forward/20261215"
RISK_PATH = RISK_DIR / "risk.npz"
BOUNDS_PATH = RISK_DIR / "bounds.npz"
N_LEVELS = [1.2, 1.3, 1.4, 1.5, 1.6, 1.8, 2.0]
EXITS = [("open", 1, "T+1开盘"), ("open", 2, "T+2开盘"), ("open", 3, "T+3开盘"),
         ("close", 1, "T+1收盘"), ("close", 2, "T+2收盘"), ("close", 3, "T+3收盘")]
CAP_BUCKETS = [("≤50亿", 0.0, 50.0), ("50-100亿", 50.0, 100.0), ("100-300亿", 100.0, 300.0),
               ("300-800亿", 300.0, 800.0), (">800亿", 800.0, 1e12)]
CAP_ORDER = [x[0] for x in CAP_BUCKETS] + ["未分类"]
WIN_THRS = [40, 50, 60, 70, 80]


def cap_bucket(mv):
    if mv is None or not np.isfinite(mv):
        return "未分类"
    for name, lo, hi in CAP_BUCKETS:
        if lo <= mv < hi:
            return name
    return "未分类"


def prev_day(days, d):
    i = bisect_left(days, d) - 1
    return days[i] if i >= 0 else ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(OUT))
    args = ap.parse_args()
    out = Path(args.out); out.mkdir(parents=True, exist_ok=True)
    print("[load]", flush=True)
    agg = pickle.loads(AGG_PATH.read_bytes())
    agg_days = sorted(k for k in agg if k[:2] == "20" and "20240102" <= k <= "20261127")
    codes = sorted({c for d in agg_days for c in agg[d]})
    n = len(codes); cmap = {c: i for i, c in enumerate(codes)}
    mp = sorted((ROOT / "data/backtest/cache").glob("marketx_20220104_*.pkl"))[-1]
    mkt = pickle.loads(mp.read_bytes()); mkt_days = sorted(mkt); mkt_idx = {d: i for i, d in enumerate(mkt_days)}
    adj = pickle.loads(ADJ_PATH.read_bytes()); basic = pickle.loads(BASIC_PATH.read_bytes())
    etf = pickle.loads(ETF_PATH.read_bytes()); ind = pickle.loads(IND_PATH.read_bytes())
    master = pickle.loads(MASTER_PATH.read_bytes()); cyq = pickle.loads(CHIP_PATH.read_bytes())
    rb = np.load(BOUNDS_PATH, allow_pickle=True); rcodes = [str(x) for x in rb["codes"]]; rdays = [str(x) for x in rb["days"]]
    risk = np.load(RISK_PATH); rpos = {d: i for i, d in enumerate(rdays)}
    rmap = {c: i for i, c in enumerate(rcodes)}
    rcode_map = np.array([rmap.get(c, -1) for c in codes], dtype=np.int32)
    print("[calc] matrices", flush=True)
    nd = len(mkt_days)
    close = np.full((nd, n), np.nan, dtype=np.float32); open_ = np.full((nd, n), np.nan, dtype=np.float32); fac = np.full((nd, n), np.nan, dtype=np.float32)
    for di, d in enumerate(mkt_days):
        row = mkt.get(d) or {}; ad = adj.get(d) or {}
        for c, j in cmap.items():
            q = row.get(c)
            if q:
                close[di, j] = q.get("close", np.nan); open_[di, j] = q.get("open", np.nan)
            if c in ad:
                fac[di, j] = ad[c]
    c_adj = close; o_adj = open_
    last_adj = np.full(n, np.nan, dtype=np.float32)
    for _di in range(nd - 1, -1, -1):
        _row = fac[_di]; _m = np.isfinite(_row) & ~np.isfinite(last_adj); last_adj[_m] = _row[_m]
    last_adj[~np.isfinite(last_adj)] = 1.0
    df = pd.DataFrame(c_adj)
    ma7 = df.rolling(7, min_periods=7).mean().to_numpy(np.float32)
    ma28 = df.rolling(28, min_periods=28).mean().to_numpy(np.float32)
    ma56 = df.rolling(56, min_periods=56).mean().to_numpy(np.float32)
    nda = len(agg_days)
    v10 = np.full((nda, n), np.nan, dtype=np.float32); vfull = np.full((nda, n), np.nan, dtype=np.float32)
    c10 = np.full((nda, n), np.nan, dtype=np.float32); amt_full = np.full((nda, n), np.nan, dtype=np.float32)
    raw_close = np.full((nda, n), np.nan, dtype=np.float32)
    for ti, d in enumerate(agg_days):
        for c, q in agg[d].items():
            j = cmap.get(c)
            if j is not None:
                v10[ti, j] = q.get("v10", np.nan); vfull[ti, j] = q.get("vfull", np.nan)
                c10[ti, j] = q.get("c10", np.nan); amt_full[ti, j] = q.get("amt_full", np.nan)
                raw_close[ti, j] = q.get("c", np.nan)
    frac = np.where((vfull > 0) & (v10 >= 0), v10 / vfull, np.nan)
    avg_amt5 = np.full_like(amt_full, np.nan); frac5 = np.full_like(frac, np.nan)
    for ti in range(5, nda):
        avg_amt5[ti] = np.nanmean(amt_full[ti - 5:ti], axis=0); frac5[ti] = np.nanmean(frac[ti - 5:ti], axis=0)
    amt10 = v10 * c10
    with np.errstate(invalid="ignore", divide="ignore"):
        Nmat = (amt10 / frac5) / avg_amt5
    Nmat[(frac5 <= 0) | ~np.isfinite(Nmat)] = np.nan
    # chip matrices (T-1 dates in agg_days)
    winner = np.full((nda, n), np.nan, dtype=np.float32); wavg = np.full((nda, n), np.nan, dtype=np.float32)
    for ti, d in enumerate(agg_days):
        rows = cyq.get(d) or {}
        for c, q in rows.items():
            j = cmap.get(c)
            if j is not None:
                winner[ti, j] = q.get("winner_rate", np.nan); wavg[ti, j] = q.get("weight_avg", np.nan)
    mstocks = master["stocks"]; mnames = master["names"]
    mainboard = np.array([mstocks.get(c, ("", "", ""))[0] == "主板" for c in codes], dtype=bool)
    list_date = np.array([mstocks.get(c, ("", "", ""))[1] or "" for c in codes])
    delist_date = np.array([mstocks.get(c, ("", "", ""))[2] or "" for c in codes])
    st_arr = np.zeros((nda, n), dtype=bool)
    for j, c in enumerate(codes):
        for start, end, name in mnames.get(c, []):
            if ("ST" in str(name).upper()) or ("退" in str(name)):
                lo = bisect_left(agg_days, str(start)); hi = nda if not end else bisect_left(agg_days, str(end)) + 1
                if hi > lo:
                    st_arr[lo:hi, j] = True
    inds = sorted(etf); indidx = {x: i for i, x in enumerate(inds)}; nin = len(inds)
    code_ind = np.array([indidx.get(ind.get(c), -1) for c in codes], dtype=np.int32)
    sect_ma = np.zeros((nda, nin), dtype=bool); etf_names = {}
    for k in inds:
        v = etf[k]; dates = [str(x) for x in v["dates"]]; cl = np.asarray(v["close"], dtype=float)
        e7 = pd.Series(cl).rolling(7, min_periods=7).mean().to_numpy()
        e28 = pd.Series(cl).rolling(28, min_periods=28).mean().to_numpy()
        e56 = pd.Series(cl).rolling(56, min_periods=56).mean().to_numpy()
        dpos = {d: i for i, d in enumerate(dates)}; etf_names[k] = (v["code"], v["name"]); ki = indidx[k]
        for ti, d in enumerate(agg_days):
            p = dpos.get(prev_day(mkt_days, d))
            if p is not None and np.isfinite(e7[p]) and np.isfinite(e28[p]) and np.isfinite(e56[p]):
                sect_ma[ti, ki] = bool(e7[p] > e28[p] > e56[p])
    # sector aggregate chip: avg winner_rate, share close>weight_avg, min 3 members
    sect_chip = np.zeros((nda, nin), dtype=bool)
    mcap = np.full((nda, n), np.nan, dtype=np.float32)
    risk_excl = np.zeros((nda, n), dtype=bool)
    for ti, d in enumerate(agg_days):
        b = basic.get(d) or {}; row = mkt.get(d) or {}
        for c, j in cmap.items():
            q = b.get(c)
            if q and q.get("total_mv"):
                mcap[ti, j] = float(q["total_mv"]) / 1e4
            elif c in row and row[c].get("circ_mv"):
                mcap[ti, j] = float(row[c]["circ_mv"]) / 1e4
        t = rpos.get(d)
        if t is not None:
            rrr = risk["all"][t]; valid = rcode_map >= 0; risk_excl[ti, valid] = rrr[rcode_map[valid]]
        vv = np.isfinite(winner[ti]) & np.isfinite(wavg[ti]) & np.isfinite(raw_close[ti]) & (raw_close[ti] > 0) & (code_ind >= 0)
        if vv.any():
            ii = code_ind[vv]; up = (raw_close[ti, vv] > wavg[ti, vv]).astype(float); win = winner[ti, vv]
            cnt = np.bincount(ii, minlength=nin); sw = np.bincount(ii, weights=win, minlength=nin); su = np.bincount(ii, weights=up, minlength=nin)
            avgw = np.where(cnt > 0, sw / np.maximum(cnt, 1), np.nan); share = np.where(cnt > 0, su / np.maximum(cnt, 1), np.nan)
            sect_chip[ti] = (cnt >= 3) & (avgw >= 50.0) & (share >= 0.5)
    funnel = []; sigs_by = defaultdict(list)
    print("[calc] variants", flush=True)
    for s_mode in ["ma", "chip"]:
        for sec_mode in ["ma", "chip", "none"]:
            wins = [0] if s_mode == "ma" else WIN_THRS
            for wthr in wins:
                if s_mode == "chip" and sec_mode == "none" and wthr != 50:
                    continue
                for ti, d in enumerate(agg_days):
                    di = mkt_idx.get(d); pdi = mkt_idx.get(prev_day(mkt_days, d)); prev_agg = ti - 1
                    if ti == 0 or di is None or pdi is None:
                        continue
                    base = (np.isfinite(vfull[ti]) & (vfull[ti] > 0) & mainboard & (list_date <= d) & ((delist_date == "") | (delist_date > d)) & (~st_arr[ti]) & (~risk_excl[ti]))
                    if s_mode == "ma":
                        stock_ok = base & np.isfinite(ma7[pdi]) & np.isfinite(ma56[pdi]) & (ma7[pdi] > ma28[pdi]) & (ma28[pdi] > ma56[pdi])
                    else:
                        chip_ok = np.isfinite(winner[prev_agg]) & np.isfinite(wavg[prev_agg]) & np.isfinite(raw_close[prev_agg]) & (raw_close[prev_agg] > wavg[prev_agg]) & (winner[prev_agg] >= wthr)
                        stock_ok = base & chip_ok
                    if sec_mode == "ma":
                        sec_ok = stock_ok & (code_ind >= 0); valid_ind = code_ind >= 0; sec_ok[valid_ind] &= sect_ma[ti, code_ind[valid_ind]]
                    elif sec_mode == "chip":
                        sec_ok = stock_ok & (code_ind >= 0); valid_ind = code_ind >= 0; sec_ok[valid_ind] &= sect_chip[prev_agg, code_ind[valid_ind]]
                    else:
                        sec_ok = stock_ok.copy()
                    price_ok = (sec_ok & np.isfinite(c_adj[pdi]) & (c_adj[pdi] < ma7[pdi]) & np.isfinite(c10[ti]) & np.isfinite(fac[di]))
                    c10_adj = c10[ti] * fac[di] / last_adj
                    price_ok &= (c10_adj > ma7[pdi])
                    nn = Nmat[ti]
                    row = dict(date=d, base=int(base.sum()), stock=int(stock_ok.sum()), sector=int(sec_ok.sum()), price=int(price_ok.sum()))
                    for lv in N_LEVELS:
                        vol_ok = price_ok & np.isfinite(nn) & (nn >= lv)
                        row["vol_" + str(lv)] = int(vol_ok.sum())
                        funnel.append(dict(stock_mode=s_mode, sector_mode=sec_mode, win_thr=wthr, N_min=lv, date=d, base=row["base"], stock=row["stock"], sector=row["sector"], price=row["price"], volume=row["vol_" + str(lv)]))
                        if lv == N_LEVELS[0]:
                            for j in np.flatnonzero(vol_ok):
                                c = codes[j]; mv = float(mcap[ti, j]) if np.isfinite(mcap[ti, j]) else None; k = int(code_ind[j])
                                sigs_by[(s_mode, sec_mode, wthr)].append(dict(date=d, code=c, industry=(ind.get(c) or ""), etf=(etf_names.get(inds[k], ("", ""))[0] if k >= 0 else ""), cap_bucket=cap_bucket(mv), total_mv=mv, N=float(nn[j]), c10=float(c10[ti, j]), entry_adj=float(c10_adj[j]), ma7=float(ma7[pdi, j]), close_prev=float(c_adj[pdi, j]), winner=float(winner[prev_agg, j]) if np.isfinite(winner[prev_agg, j]) else None, weight_avg=float(wavg[prev_agg, j]) if np.isfinite(wavg[prev_agg, j]) else None))
    print("[calc] signals done", {k: len(v) for k, v in sigs_by.items()}, flush=True)
    # eval all variants
    def summarize(sub):
        if not sub:
            return dict(n=0, days=0, win_rate=np.nan, avg_ret=np.nan, median_ret=np.nan, port_cum=np.nan, port_mdd=np.nan)
        rets = np.array([t["ret"] for t in sub], dtype=float)
        cohort = defaultdict(lambda: defaultdict(list))
        for t in sub:
            for d, r in t["path"]:
                cohort[t["date"]][d].append(r)
        cm = {c: {d: float(np.mean(v)) for d, v in dd.items()} for c, dd in cohort.items()}
        byday = defaultdict(list)
        for c, dd in cm.items():
            for d, r in dd.items():
                byday[d].append(r)
        days = sorted(byday); pr = np.array([float(np.mean(byday[d])) for d in days]); nav = np.cumprod(1.0 + pr)
        peak = np.maximum.accumulate(np.concatenate([[1.0], nav])); mdd = float(np.max(1.0 - np.concatenate([[1.0], nav]) / peak))
        return dict(n=len(sub), days=len({t["date"] for t in sub}), win_rate=float(np.mean(rets > 0)), avg_ret=float(np.mean(rets)), median_ret=float(np.median(rets)), port_cum=float(nav[-1] - 1.0) if len(nav) else 0.0, port_mdd=mdd)
    rows = []
    for key, sigs in sigs_by.items():
        s_mode, sec_mode, wthr = key
        trades = []
        for s in sigs:
            ti = mkt_idx.get(s["date"]); entry = s["entry_adj"]
            if ti is None or not np.isfinite(entry) or entry <= 0:
                continue
            for kind, h, label in EXITS:
                xi = ti + h
                if xi >= len(mkt_days):
                    continue
                ex = o_adj[xi, cmap[s["code"]]] if kind == "open" else c_adj[xi, cmap[s["code"]]]
                if not np.isfinite(ex) or ex <= 0:
                    continue
                path = []; ok = True
                for k in range(0, h + 1):
                    di = ti + k; j = cmap[s["code"]]
                    if k == 0:
                        px = c_adj[di, j]
                        if not np.isfinite(px):
                            ok = False; break
                        r = px / entry - 1.0
                    elif k < h or kind == "close":
                        px = c_adj[di, j]; prev = c_adj[di - 1, j]
                        if not (np.isfinite(px) and np.isfinite(prev) and prev > 0):
                            ok = False; break
                        r = px / prev - 1.0
                    else:
                        px = o_adj[di, j]; prev = c_adj[di - 1, j]
                        if not (np.isfinite(px) and np.isfinite(prev) and prev > 0):
                            ok = False; break
                        r = px / prev - 1.0
                    path.append((mkt_days[di], float(r)))
                if ok:
                    trades.append(dict(s, exit=label, kind=kind, h=h, ret=float(ex / entry - 1.0), path=path))
        for lv in N_LEVELS:
            for kind, h, label in EXITS:
                rows.append(dict(stock_mode=s_mode, sector_mode=sec_mode, win_thr=wthr, N_min=lv, exit=label, scope="all", cap_bucket="all", **summarize([t for t in trades if t["N"] >= lv and t["exit"] == label])))
        print("eval", key, len(trades), flush=True)
    pd.DataFrame(rows).to_csv(out / "summary.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(funnel).to_csv(out / "funnel_daily.csv", index=False, encoding="utf-8-sig")
    # funnel summary N=1.5
    ff = pd.DataFrame(funnel); ff = ff[ff.N_min == 1.5]
    fsum = ff.groupby(["stock_mode", "sector_mode", "win_thr"])[["base", "stock", "sector", "price", "volume"]].mean().reset_index()
    fsum.to_csv(out / "funnel_summary.csv", index=False, encoding="utf-8-sig")
    print("[done]", out, flush=True)


if __name__ == "__main__":
    main()