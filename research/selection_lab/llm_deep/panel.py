#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""LLM+Deep 选股研究：构建 2022-2026 面板（v2，含静态横截面特征与题材热度）。

口径说明
- R: (ndays, ncodes, 8) 20 日序列特征，逐日全市场横截面百分位（0..1）。
- EX[h]: 相对上证超额 = 个股 T+1 开盘→T+1+h 开盘 − 上证同期开盘收益。
- STAT: (ndays, ncodes, 12) 静态横截面特征（同样逐日全市场百分位）。
- HEAT: (ndays, nthemes) 题材内涨停/准涨停数（pct_chg>=9.8 近似，训练与推理同口径）。
- CTX: 每日市场事件上下文。
全部特征只用 T 日收盘及以前信息；标签用于训练且全部落在训练折内。
"""
from __future__ import annotations

import pickle
import sys
import time
from pathlib import Path

import numpy as np
from scipy.stats import rankdata

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
import scripts.backtest_plan_portfolio as B  # noqa: E402

CACHE = ROOT / "data/backtest/cache/marketx_20220104_20261127.pkl"
ROWS = ROOT / "research/selection_lab/rows_prod.pkl"
OUT = ROOT / "research/selection_lab/llm_deep/panel.pkl"
START, END = "20220104", "20261127"
FEATURES = ["ret", "pct", "range", "close_pos", "lnamt", "turnover", "vr", "gap"]
STAT_NAMES = ["dist20", "mom3", "ret5", "close_pos", "turnover", "lncirc", "lnamt",
              "vr", "atr_pct", "heat", "pct", "gap"]
CTX_NAMES = ["idx_pct", "idx_gap", "idx_ma20", "idx_ret5", "breadth", "lu_ratio",
             "mean_pct", "std_pct", "amt_ratio", "regime_up", "regime_down"]


def _nanmean_rows(a):
    m = np.isfinite(a)
    return np.where(m.sum(1) > 0, np.nansum(np.where(m, a, 0.0), 1) / np.maximum(m.sum(1), 1), np.nan)


def _xrank(F):
    """(nd, nc) -> 逐日横截面百分位 0..1（NaN 保持 NaN）。"""
    nd, nc = F.shape
    R = np.full(F.shape, np.nan, np.float32)
    for i in range(nd):
        v = F[i]
        m = np.isfinite(v)
        n = int(m.sum())
        if n > 2:
            R[i, m] = ((rankdata(v[m]) - 0.5) / n).astype(np.float32)
    return R


def build():
    t0 = time.time()
    pro = B.TX._pro()
    cal = pro.trade_cal(exchange="SSE", start_date=START, end_date=END)
    cal_days = sorted(str(d) for d in cal[cal["is_open"] == 1]["cal_date"])
    mkt = pickle.loads(CACHE.read_bytes())
    days = [d for d in cal_days if d in mkt]
    allcodes = sorted(set().union(*[set(mkt[d]) for d in days]))
    nd, nc = len(days), len(allcodes)
    ci = {c: i for i, c in enumerate(allcodes)}
    print(f"[panel] days={nd} codes={nc} load={time.time()-t0:.0f}s", flush=True)

    O = np.full((nd, nc), np.nan, np.float32); H = np.full((nd, nc), np.nan, np.float32)
    L = np.full((nd, nc), np.nan, np.float32); C = np.full((nd, nc), np.nan, np.float32)
    PC = np.full((nd, nc), np.nan, np.float32); AMT = np.full((nd, nc), np.nan, np.float32)
    TOR = np.full((nd, nc), np.nan, np.float32); PCT = np.full((nd, nc), np.nan, np.float32)
    CMV = np.full((nd, nc), np.nan, np.float32)
    for i, d in enumerate(days):
        for c, v in mkt[d].items():
            j = ci.get(c)
            if j is None:
                continue
            O[i, j] = v["open"]; H[i, j] = v["high"]; L[i, j] = v["low"]; C[i, j] = v["close"]
            PC[i, j] = v["pre_close"]; AMT[i, j] = v["amount"]
            TOR[i, j] = v.get("turnover_rate") or 0.0; PCT[i, j] = v.get("pct_chg") or 0.0
            CMV[i, j] = v.get("circ_mv") or 0.0
    print(f"[panel] matrices {time.time()-t0:.0f}s", flush=True)

    with np.errstate(invalid="ignore", divide="ignore"):
        # ---------- 8 个序列日特征 ----------
        F = np.full((nd, nc, 8), np.nan, np.float32)
        F[:, :, 0] = C / PC - 1.0
        F[:, :, 1] = PCT / 100.0
        F[:, :, 2] = (H - L) / C
        F[:, :, 3] = np.where(H > L, (C - L) / (H - L), 0.5)
        F[:, :, 4] = np.log1p(np.maximum(AMT, 0.0))
        F[:, :, 5] = TOR / 100.0
        A = np.where(np.isfinite(AMT), AMT, 0.0)
        valid = np.isfinite(AMT)
        cs = np.vstack([np.zeros((1, nc)), np.cumsum(A, axis=0, dtype=np.float64)])
        cv = np.vstack([np.zeros((1, nc)), np.cumsum(valid.astype(np.float64), axis=0)])
        t = np.arange(nd); hi = t; lo = np.maximum(t - 5, 0)
        s5 = cs[hi] - cs[lo]; c5 = cv[hi] - cv[lo]
        mean5 = np.where(c5 > 0, s5 / np.maximum(c5, 1), np.nan)
        F[:, :, 6] = np.where((c5 > 0) & (mean5 > 0), AMT / mean5, 1.0)
        F[:, :, 7] = O / PC - 1.0
    F = np.where(np.isfinite(F), F, np.nan)

    R = np.full((nd, nc, 8), np.nan, np.float32)
    for f in range(8):
        R[:, :, f] = _xrank(F[:, :, f])
    print(f"[panel] ranks {time.time()-t0:.0f}s", flush=True)

    # ---------- 静态特征（12 个） ----------
    with np.errstate(invalid="ignore", divide="ignore"):
        Cf = np.where(np.isfinite(C), C, np.nan)
        cs_c = np.vstack([np.zeros((1, nc)), np.cumsum(np.nan_to_num(Cf), axis=0)])
        cnt_c = np.vstack([np.zeros((1, nc)), np.cumsum(np.isfinite(Cf).astype(np.float64), axis=0)])
        ma20 = np.full((nd, nc), np.nan, np.float32)
        for i in range(19, nd):
            s = cs_c[i + 1] - cs_c[i - 19]; n = cnt_c[i + 1] - cnt_c[i - 19]
            ma20[i] = np.where(n >= 15, s / np.maximum(n, 1), np.nan)
        dist20 = C / ma20 - 1.0
        mom3 = C / np.vstack([np.full((3, nc), np.nan), C[:-3]]) - 1.0
        ret5 = C / np.vstack([np.full((5, nc), np.nan), C[:-5]]) - 1.0
        tr = np.where(np.isfinite(PC) & (PC > 0), (H - L) / PC, np.nan) * 100.0
        atr = np.full((nd, nc), np.nan, np.float32)
        cs_tr = np.vstack([np.zeros((1, nc)), np.cumsum(np.nan_to_num(tr), axis=0)])
        cnt_tr = np.vstack([np.zeros((1, nc)), np.cumsum(np.isfinite(tr).astype(np.float64), axis=0)])
        for i in range(12, nd):
            s = cs_tr[i + 1] - cs_tr[i - 11]; n = cnt_tr[i + 1] - cnt_tr[i - 11]
            atr[i] = np.where(n >= 8, s / np.maximum(n, 1), np.nan)

    # 题材热度：题材内 pct_chg>=9.8 的只数
    th = B.PF.load_themes_cached(pro, 40)
    theme_names = sorted(th)
    universe = sorted(set().union(*th.values()))
    U = [ci[c] for c in universe if c in ci]
    cim = {c: i for i, c in enumerate(universe)}
    HEAT = np.zeros((nd, len(theme_names)), np.float32)
    tm_idx = []
    near_lu = np.where(np.isfinite(PCT), PCT >= 9.8, False)
    for ti, name in enumerate(theme_names):
        idxs = [ci[c] for c in th[name] if c in ci]
        tm_idx.append(np.array(sorted(set(idxs)), dtype=np.int32))
        if len(idxs):
            HEAT[:, ti] = near_lu[:, idxs].sum(1)
    # 代码 -> 题材索引
    code_themes = [[] for _ in universe]
    for ti, name in enumerate(theme_names):
        for c in th[name]:
            j = cim.get(c)
            if j is not None:
                code_themes[j].append(ti)
    STAT = np.full((nd, len(universe), len(STAT_NAMES)), np.nan, np.float32)
    base = {
        "dist20": dist20, "mom3": mom3, "ret5": ret5, "close_pos": F[:, :, 3],
        "turnover": F[:, :, 5], "lncirc": np.log(np.maximum(CMV, 1.0)),
        "lnamt": F[:, :, 4], "vr": F[:, :, 6], "atr_pct": atr, "pct": F[:, :, 1],
        "gap": F[:, :, 7],
    }
    for si, name in enumerate(STAT_NAMES):
        if name == "heat":
            Hc = np.zeros((nd, len(universe)), np.float32)
            for j, tis in enumerate(code_themes):
                if tis:
                    Hc[:, j] = HEAT[:, tis].max(1)
            STAT[:, :, si] = _xrank(Hc)
        else:
            STAT[:, :, si] = _xrank(np.asarray(base[name], np.float32))[:, U]
    print(f"[panel] stat {time.time()-t0:.0f}s", flush=True)

    # ---------- 指数 / 标签 / 上下文 ----------
    idx = pro.index_daily(ts_code="000001.SH", start_date=days[0], end_date=days[-1]).sort_values("trade_date")
    imap = {str(r["trade_date"]): r for _, r in idx.iterrows()}
    io = np.array([float(imap[d]["open"]) for d in days]); ic = np.array([float(imap[d]["close"]) for d in days])
    ipc = np.array([float(imap[d]["pre_close"]) for d in days]); ip = np.array([float(imap[d]["pct_chg"]) for d in days])
    Ou = O[:, U]
    EX = {}
    for h in (1, 2, 3):
        ex = np.full((nd, len(U)), np.nan, np.float32)
        if nd > h + 1:
            r = Ou[1 + h:nd] / Ou[1:nd - h] - 1.0
            b = io[1 + h:nd] / io[1:nd - h] - 1.0
            ex[0:nd - h - 1] = (r - b[:, None]).astype(np.float32)
        EX[h] = ex

    mvalid = np.isfinite(PCT); nv = np.maximum(mvalid.sum(1), 1)
    breadth = np.where(mvalid, PCT > 0, 0).sum(1) / nv
    lu_ratio = np.where(mvalid, PCT >= 9.8, 0).sum(1) / nv
    mean_pct = _nanmean_rows(PCT)
    std_pct = np.sqrt(_nanmean_rows((PCT - mean_pct[:, None]) ** 2))
    tot_amt = np.nansum(np.where(mvalid, AMT, 0.0), 1)
    amt_ma5 = np.array([np.nan if i < 5 else np.mean(tot_amt[i - 5:i]) for i in range(nd)])
    amt_ratio = np.where(np.isfinite(amt_ma5) & (amt_ma5 > 0), tot_amt / np.maximum(amt_ma5, 1), 1.0)
    ma20i = np.array([np.nan if i < 19 else ic[i - 19:i + 1].mean() for i in range(nd)])
    ma20p = np.array([np.nan if i < 24 else ic[i - 23:i - 3].mean() for i in range(nd)])
    idx_ma20 = np.where(np.isfinite(ma20i) & (ma20i > 0), ic / ma20i - 1, 0.0)
    idx_ret5 = np.array([0.0 if i < 5 else ic[i] / ic[i - 5] - 1 for i in range(nd)])
    regime_up = np.array([1.0 if (np.isfinite(ma20i[i]) and np.isfinite(ma20p[i]) and ic[i] > ma20i[i] and ma20i[i] > ma20p[i]) else 0.0 for i in range(nd)])
    regime_dn = np.array([1.0 if (np.isfinite(ma20i[i]) and np.isfinite(ma20p[i]) and ic[i] < ma20i[i] and ma20i[i] < ma20p[i]) else 0.0 for i in range(nd)])
    idx_gap = io / ipc - 1.0
    CTX = np.column_stack([ip, idx_gap, idx_ma20, idx_ret5, breadth, lu_ratio, mean_pct,
                           std_pct, amt_ratio, regime_up, regime_dn]).astype(np.float32)
    CTX = np.where(np.isfinite(CTX), CTX, 0.0)

    # ---------- 候选 ----------
    obj = pickle.loads(ROWS.read_bytes())
    rows_days = [str(d) for d in obj["days"]]
    di = {d: i for i, d in enumerate(days)}
    cand = []
    for k in list(obj["rows"].keys()):
        for r in obj["rows"][k]:
            cand.append(r)
    cday = np.array([di[str(r["signal_date"])] for r in cand], dtype=np.int32)
    ccode = np.array([cim.get(str(r["code"]), -1) for r in cand], dtype=np.int32)
    keep = ccode >= 0
    cand = [c for c, kk in zip(cand, keep) if kk]
    cday, ccode = cday[keep], ccode[keep]
    win_ok = np.zeros(len(cand), bool)
    for i in range(len(cand)):
        if cday[i] >= 19:
            w = R[cday[i] - 19: cday[i] + 1, U[ccode[i]], :]
            win_ok[i] = bool(np.isfinite(w).all())
    keep2 = np.where(win_ok)[0]
    cand = [cand[i] for i in keep2]; cday = cday[keep2]; ccode = ccode[keep2]
    print(f"[panel] cand {len(cand)} (raw 7494, universe {int(keep.sum())})", flush=True)

    out = {"days": days, "codes": universe, "R": R[:, U, :], "STAT": STAT, "EX": EX,
           "CTX": CTX, "CTX_names": CTX_NAMES, "STAT_names": STAT_NAMES,
           "idx": {"open": io, "close": ic, "pct": ip},
           "rows_days": rows_days, "cand": cand, "cand_day": cday, "cand_code": ccode,
           "features": FEATURES, "themes": theme_names, "theme_heat": HEAT,
           "theme_members": tm_idx, "code_themes": code_themes,
           "built": time.strftime("%Y-%m-%d %H:%M:%S")}
    OUT.write_bytes(pickle.dumps(out, protocol=4))
    print(f"[panel] saved {OUT.stat().st_size/1e6:.0f}MB total {time.time()-t0:.0f}s", flush=True)
    return out


if __name__ == "__main__":
    build()
