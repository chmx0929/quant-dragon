#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""盘中每10分钟扫描回测：T-1收盘选出候选，T日9:40起每10分钟扫描“收回MA7 + 预估量能N>=1.5”，首次触发买入；T+1/2/3开盘/收盘卖出。"""
from __future__ import annotations

import argparse
from bisect import bisect_left
from collections import defaultdict
import json
import pickle
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor, as_completed

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "artifacts/intraday_scan_funnel_20261216"
AGG_PATH = ROOT / "data/mins/agg5_mainboard_20240102_20261127.pkl"
ETF_PATH = ROOT / "data/etf/industry_etf_qfq_20261204.pkl"
IND_PATH = ROOT / "research/selection_lab/industry_map.pkl"
MASTER_PATH = ROOT / "data/alt/v7_security_master.pkl"
BASIC_PATH = ROOT / "data/alt/basic_20220104-20261130.pkl"
ADJ_PATH = ROOT / "data/adj/adj_factor.pkl"
RISK_DIR = ROOT / "artifacts/p01_business_replacement_20261215/discovery/reviewed/gross/strict/forward/20261215"
RISK_PATH = RISK_DIR / "risk.npz"
BOUNDS_PATH = RISK_DIR / "bounds.npz"
MIN_DIR = ROOT / "data/minute/by_stock"
N_THR = 1.5
BOUNDARIES = ["09:40", "09:50", "10:00", "10:10", "10:20", "10:30", "10:40", "10:50", "11:00", "11:10", "11:20", "11:30",
              "13:10", "13:20", "13:30", "13:40", "13:50", "14:00", "14:10", "14:20", "14:30", "14:40", "14:50", "15:00"]
IDX10 = BOUNDARIES.index("10:00")
EXITS = [("open", 1, "T+1开盘"), ("open", 2, "T+2开盘"), ("open", 3, "T+3开盘"),
         ("close", 1, "T+1收盘"), ("close", 2, "T+2收盘"), ("close", 3, "T+3收盘")]
CAP_BUCKETS = [("≤50亿", 0.0, 50.0), ("50-100亿", 50.0, 100.0), ("100-300亿", 100.0, 300.0),
               ("300-800亿", 300.0, 800.0), (">800亿", 800.0, 1e12)]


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


def load_daily():
    agg = pickle.loads(AGG_PATH.read_bytes())
    agg_days = sorted(k for k in agg if k[:2] == "20" and "20240102" <= k <= "20261127")
    codes = sorted({c for d in agg_days for c in agg[d]})
    n = len(codes); cmap = {c: i for i, c in enumerate(codes)}
    mp = sorted((ROOT / "data/backtest/cache").glob("marketx_20220104_*.pkl"))[-1]
    mkt = pickle.loads(mp.read_bytes()); mkt_days = sorted(mkt); mkt_idx = {d: i for i, d in enumerate(mkt_days)}
    adj = pickle.loads(ADJ_PATH.read_bytes()); basic = pickle.loads(BASIC_PATH.read_bytes())
    etf = pickle.loads(ETF_PATH.read_bytes()); ind = pickle.loads(IND_PATH.read_bytes()); master = pickle.loads(MASTER_PATH.read_bytes())
    rb = np.load(BOUNDS_PATH, allow_pickle=True); rcodes = [str(x) for x in rb["codes"]]; rdays = [str(x) for x in rb["days"]]
    risk = np.load(RISK_PATH); rpos = {d: i for i, d in enumerate(rdays)}; rmap = {c: i for i, c in enumerate(rcodes)}
    rcode_map = np.array([rmap.get(c, -1) for c in codes], dtype=np.int32)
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
    last_adj = np.full(n, np.nan, dtype=np.float32)
    for _di in range(nd - 1, -1, -1):
        _row = fac[_di]; _m = np.isfinite(_row) & ~np.isfinite(last_adj); last_adj[_m] = _row[_m]
    last_adj[~np.isfinite(last_adj)] = 1.0
    raw_close = close * last_adj[None, :] / fac
    c_adj = close; o_adj = open_
    dfq = pd.DataFrame(c_adj); dfr = pd.DataFrame(raw_close)
    ma7 = dfq.rolling(7, min_periods=7).mean().to_numpy(np.float32); ma28 = dfq.rolling(28, min_periods=28).mean().to_numpy(np.float32); ma56 = dfq.rolling(56, min_periods=56).mean().to_numpy(np.float32)
    raw_ma7 = dfr.rolling(7, min_periods=7).mean().to_numpy(np.float32)
    nda = len(agg_days)
    vfull = np.full((nda, n), np.nan, dtype=np.float32); c10 = np.full((nda, n), np.nan, dtype=np.float32); amt_full = np.full((nda, n), np.nan, dtype=np.float32)
    for ti, d in enumerate(agg_days):
        for c, q in agg[d].items():
            j = cmap.get(c)
            if j is not None:
                vfull[ti, j] = q.get("vfull", np.nan); c10[ti, j] = q.get("c10", np.nan); amt_full[ti, j] = q.get("amt_full", np.nan)
    mstocks = master["stocks"]; mnames = master["names"]
    mainboard = np.array([mstocks.get(c, ("", "", ""))[0] == "主板" for c in codes], dtype=bool)
    list_date = np.array([mstocks.get(c, ("", "", ""))[1] or "" for c in codes]); delist_date = np.array([mstocks.get(c, ("", "", ""))[2] or "" for c in codes])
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
        e7 = pd.Series(cl).rolling(7, min_periods=7).mean().to_numpy(); e28 = pd.Series(cl).rolling(28, min_periods=28).mean().to_numpy(); e56 = pd.Series(cl).rolling(56, min_periods=56).mean().to_numpy()
        dpos = {d: i for i, d in enumerate(dates)}; etf_names[k] = (v["code"], v["name"]); ki = indidx[k]
        for ti, d in enumerate(agg_days):
            p = dpos.get(prev_day(mkt_days, d))
            if p is not None and p > 0 and np.isfinite(e7[p]) and np.isfinite(e28[p]) and np.isfinite(e56[p]):
                sect_ma[ti, ki] = bool(e7[p] > e28[p] > e56[p] and e7[p] > e7[p - 1])
    mcap = np.full((nda, n), np.nan, dtype=np.float32); risk_excl = np.zeros((nda, n), dtype=bool)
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
    return dict(agg_days=agg_days, codes=codes, cmap=cmap, mkt_days=mkt_days, mkt_idx=mkt_idx, raw_ma7=raw_ma7, c_adj=c_adj, o_adj=o_adj,
                fac=fac, last_adj=last_adj, raw_close=raw_close, ma7=ma7, ma28=ma28, ma56=ma56, mainboard=mainboard,
                list_date=list_date, delist_date=delist_date, st_arr=st_arr, code_ind=code_ind, sect_ma=sect_ma,
                etf_names=etf_names, etf_inds=inds, ind=ind, mcap=mcap, risk_excl=risk_excl, nda=nda, n=n)


def scan_code(task):
    code, items, mkt_days = task
    fp = MIN_DIR / (code.replace(".", "_") + ".parquet")
    if not fp.exists():
        return []
    need = set()
    for x in items:
        ti = x["ti"]
        need.add(mkt_days[ti])
        need.update(mkt_days[max(0, ti - 5):ti])
    try:
        df = pd.read_parquet(fp, columns=["trade_time", "close", "vol", "amount"])
    except Exception:
        return []
    dt = pd.to_datetime(df["trade_time"])
    df["d"] = dt.dt.strftime("%Y%m%d"); df["hm"] = dt.dt.strftime("%H:%M")
    df = df[df["d"].isin(need)]
    if df.empty:
        return []
    daydata = {}
    for d, g in df.groupby("d", sort=False):
        g = g.sort_values("hm")
        if not np.isfinite(g["close"].to_numpy()).any():
            continue
        hm = g["hm"].to_numpy(); cv = np.cumsum(g["vol"].to_numpy(dtype=float)); ca = np.cumsum(g["amount"].to_numpy(dtype=float))
        pos = np.searchsorted(hm, BOUNDARIES, side="right") - 1
        ok = pos >= 0
        if not ok.any():
            continue
        px = np.full(len(BOUNDARIES), np.nan); vv = np.full(len(BOUNDARIES), np.nan); aa = np.full(len(BOUNDARIES), np.nan)
        px[ok] = g["close"].to_numpy()[pos[ok]]; vv[ok] = cv[pos[ok]]; aa[ok] = ca[pos[ok]]
        daydata[d] = dict(px=px, vv=vv, aa=aa, vfull=float(cv[-1]), afull=float(ca[-1]))
    out = []
    for x in items:
        T = x["T"]; ti = x["ti"]; td = daydata.get(T)
        if td is None or not (td["vfull"] > 0 and td["afull"] > 0):
            continue
        prev5 = mkt_days[max(0, ti - 5):ti]
        if len(prev5) < 5:
            continue
        hd = [daydata.get(q) for q in prev5]
        if any(h is None or not (h["vfull"] > 0 and h["afull"] > 0) for h in hd):
            continue
        avg_amt5 = np.mean([h["afull"] for h in hd])
        hit = None; at10 = None
        for b, tm in enumerate(BOUNDARIES):
            if not (np.isfinite(td["px"][b]) and np.isfinite(td["vv"][b]) and np.isfinite(td["aa"][b])):
                continue
            frac = np.mean([h["vv"][b] / h["vfull"] for h in hd])
            if not np.isfinite(frac) or frac <= 0:
                continue
            Nv = (td["aa"][b] / frac) / avg_amt5
            if td["px"][b] > x["ma7"] and Nv >= N_THR:
                hh = dict(b=b, time=tm, price=float(td["px"][b]), N=float(Nv))
                if hit is None:
                    hit = hh
                if b == IDX10:
                    at10 = hh
                if hit is not None and at10 is not None:
                    break
        if hit is None and at10 is None:
            continue
        base = dict(T=T, T1=x["T1"], code=code, ti=ti, ma7=x["ma7"], cap_bucket=x["cap_bucket"], industry=x["industry"], etf=x["etf"])
        if hit is not None:
            out.append(dict(base, mode="first", buy_time=hit["time"], buy_price=hit["price"], scan_N=hit["N"], scan_b=hit["b"]))
        if at10 is not None:
            out.append(dict(base, mode="at10", buy_time=at10["time"], buy_price=at10["price"], scan_N=at10["N"], scan_b=at10["b"]))
    return out



def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--limit-days", type=int, default=0)
    args = ap.parse_args()
    out = Path(args.out); out.mkdir(parents=True, exist_ok=True)
    print("[load] daily", flush=True)
    D = load_daily()
    agg_days = D["agg_days"]; codes = D["codes"]; cmap = D["cmap"]; mkt_days = D["mkt_days"]; mkt_idx = D["mkt_idx"]
    raw_ma7 = D["raw_ma7"]; c_adj = D["c_adj"]; o_adj = D["o_adj"]; fac = D["fac"]; last_adj = D["last_adj"]; raw_close = D["raw_close"]
    ma7 = D["ma7"]; ma28 = D["ma28"]; ma56 = D["ma56"]; mainboard = D["mainboard"]; list_date = D["list_date"]; delist_date = D["delist_date"]
    st_arr = D["st_arr"]; code_ind = D["code_ind"]; sect_ma = D["sect_ma"]; etf_names = D["etf_names"]; inds = D["etf_inds"]; ind = D["ind"]
    mcap = D["mcap"]; risk_excl = D["risk_excl"]
    # candidates by T (buy day), selected at T-1 close
    cands = []
    for ti, d in enumerate(agg_days):
        di = mkt_idx.get(d); pdi = di - 1 if di is not None else None
        if ti == 0 or di is None or pdi is None or pdi < 1:
            continue
        pia = ti - 1
        if D["agg_days"][pia] != mkt_days[pdi]:
            continue
        dprev = mkt_days[pdi]
        base = (mainboard & (list_date <= dprev) & ((delist_date == "") | (delist_date > dprev)) & (~st_arr[pia]) & (~risk_excl[pia]))
        stock_ok = base & np.isfinite(ma7[pdi]) & np.isfinite(ma56[pdi]) & (ma7[pdi] > ma28[pdi]) & (ma28[pdi] > ma56[pdi])
        sec_ok = stock_ok & (code_ind >= 0); valid = code_ind >= 0
        sec_ok[valid] &= sect_ma[ti, code_ind[valid]]
        below = sec_ok & np.isfinite(raw_close[pdi]) & np.isfinite(raw_ma7[pdi]) & (raw_close[pdi] < raw_ma7[pdi])
        for j in np.flatnonzero(below):
            c = codes[j]; k = int(code_ind[j]); mv = float(mcap[pia, j]) if np.isfinite(mcap[pia, j]) else None
            cands.append(dict(T=d, T1=dprev, code=c, ma7=float(raw_ma7[pdi, j]), cap_bucket=cap_bucket(mv), total_mv=mv,
                              industry=(ind.get(c) or ""), etf=(etf_names.get(inds[k], ("", ""))[0] if k >= 0 else ""), ti=di, pdi=pdi))
    if args.limit_days:
        keep = set(agg_days[-args.limit_days:])
        cands = [x for x in cands if x["T"] in keep]
    bycode = defaultdict(list)
    for x in cands:
        bycode[x["code"]].append(x)
    print("[cands]", len(cands), "codes", len(bycode), flush=True)
    # scan minute data per candidate code (parallel)
    triggers_by_mode = {"only10": [], "from10": [], "all": [], "at10": []}
    time_counts = defaultdict(int)
    tasks = [(code, items, mkt_days) for code, items in bycode.items()]
    done = 0
    with ProcessPoolExecutor(max_workers=8) as ex:
        futs = [ex.submit(scan_code, t) for t in tasks]
        for f in as_completed(futs):
            done += 1
            for h in f.result():
                code = h["code"]; ti = h["ti"]; time = h["buy_time"]
                entry_adj = h["buy_price"] * fac[ti, cmap[code]] / last_adj[cmap[code]]
                if not (np.isfinite(entry_adj) and entry_adj > 0):
                    continue
                tr = dict(h, entry_adj=float(entry_adj))
                b = h["scan_b"]; hmode = h["mode"]
                if hmode == "at10":
                    triggers_by_mode["at10"].append(tr)
                else:
                    for mode, bs in (("only10", [IDX10]), ("from10", list(range(IDX10, len(BOUNDARIES)))), ("all", list(range(0, len(BOUNDARIES))))):
                        if b in bs:
                            if mode == "only10" and b != IDX10:
                                continue
                            triggers_by_mode[mode].append(tr)
                    time_counts[time] += 1
            if done % 100 == 0:
                print("[scan]", done, "/", len(tasks), "triggers", {k: len(v) for k, v in triggers_by_mode.items()}, flush=True)
    print("[scan done]", {k: len(v) for k, v in triggers_by_mode.items()}, flush=True)
    # evaluate
    def eval_mode(mode, sigs):
        trades = []
        for s in sigs:
            ti = s["ti"]; entry = s["entry_adj"]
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
        return trades

    def summarize(sub):
        if not sub:
            return dict(n=0, days=0, win_rate=np.nan, avg_ret=np.nan, median_ret=np.nan, port_cum=np.nan, port_mdd=np.nan)
        rets = np.array([t["ret"] for t in sub], dtype=float)
        cohort = defaultdict(lambda: defaultdict(list))
        for t in sub:
            for d, r in t["path"]:
                cohort[t["T"]][d].append(r)
        cm = {c: {d: float(np.mean(v)) for d, v in dd.items()} for c, dd in cohort.items()}
        byday = defaultdict(list)
        for c, dd in cm.items():
            for d, r in dd.items():
                byday[d].append(r)
        days = sorted(byday); pr = np.array([float(np.mean(byday[d])) for d in days]); nav = np.cumprod(1.0 + pr)
        peak = np.maximum.accumulate(np.concatenate([[1.0], nav])); mdd = float(np.max(1.0 - np.concatenate([[1.0], nav]) / peak))
        return dict(n=len(sub), days=len({t["T"] for t in sub}), win_rate=float(np.mean(rets > 0)), avg_ret=float(np.mean(rets)), median_ret=float(np.median(rets)), port_cum=float(nav[-1] - 1.0) if len(nav) else 0.0, port_mdd=mdd)

    alltr = {}
    rows = []; yearly = []; caprows = []
    for mode in ("at10", "only10", "from10", "all"):
        tr = eval_mode(mode, triggers_by_mode[mode]); alltr[mode] = tr
        for kind, h, label in EXITS:
            rows.append(dict(mode=mode, exit=label, scope="all", cap_bucket="all", **summarize([t for t in tr if t["exit"] == label])))
        for y in (2024, 2025, 2026):
            for kind, h, label in EXITS:
                yearly.append(dict(mode=mode, year=y, exit=label, **summarize([t for t in tr if t["exit"] == label and t["T"].startswith(str(y))])))
        for cb in [x[0] for x in CAP_BUCKETS]:
            for kind, h, label in EXITS:
                caprows.append(dict(mode=mode, cap_bucket=cb, exit=label, **summarize([t for t in tr if t["exit"] == label and t["cap_bucket"] == cb])))
        print("[eval]", mode, len(tr), flush=True)
    pd.DataFrame(rows).to_csv(out / "summary.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(yearly).to_csv(out / "yearly.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(caprows).to_csv(out / "cap.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame([dict(time=k, count=int(v)) for k, v in time_counts.items()]).sort_values("time").to_csv(out / "trigger_times.csv", index=False, encoding="utf-8-sig")
    sigs = []
    for mode in ("at10", "only10", "from10", "all"):
        for s in triggers_by_mode[mode]:
            sigs.append(dict(mode=mode, T=s["T"], T1=s["T1"], code=s["code"], buy_time=s["buy_time"], buy_price=s["buy_price"], scan_N=s["scan_N"], ma7=s["ma7"], cap_bucket=s["cap_bucket"], industry=s["industry"], etf=s["etf"]))
    pd.DataFrame(sigs).to_csv(out / "signals.csv", index=False, encoding="utf-8-sig")
    meta = dict(mode="intraday_10min_scan", n_thr=N_THR, candidates=len(cands), candidate_codes=len(bycode),
                boundaries=BOUNDARIES, triggers={k: len(v) for k, v in triggers_by_mode.items()},
                scan_start="09:40", scan_end="15:00", buy="first 10-min bar close where price>MA7 and N>=1.5", sell="T+1/2/3 open/close",
                data=dict(minute_dir=str(MIN_DIR.relative_to(ROOT))))
    (out / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print("[done]", out, flush=True)


if __name__ == "__main__":
    main()