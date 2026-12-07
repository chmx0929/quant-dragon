# -*- coding: utf-8 -*-
"""调整时长 vs 后续上涨幅度：全市场事件研究（2022-2026，qfq 本地缓存）。

定义（两种口径）：
  A. 调整中样本：close 低于前 20 日最高（或 60 日最高）时，记录「距最近一次创 20 日新高（60 日新高）的天数」D；
     未来 20 日涨幅 = max(close[t+1..t+20])/close[t]-1（上涨幅度）、close[t+20]/close[t]-1（持有收益）、
     以及相对同期上证的超额。按 D 分桶看均值/中位/胜率。
  B. 突破样本：当日创 20 日新高（close > 前 20 日最高），记录「本次新高距上一次新高的间隔」D_prev；
     看突破后的 10/20 日上涨幅度。直接检验「横越长、竖越高」。
过滤：主板、当日成交额 ≥1.25 亿、t≥60、未来 20 日可用。
"""
import pickle, sys, json
from pathlib import Path
import numpy as np
ROOT = Path(r"E:/quant-dragon")

mkt = pickle.loads((ROOT/"data/backtest/cache/marketx_live.pkl").read_bytes())
days = sorted(mkt)
codes = sorted({c for d in mkt for c in mkt[d]})
n_d, n_c = len(days), len(codes)
ci = {c:i for i,c in enumerate(codes)}
C = np.full((n_d, n_c), np.nan); A = np.full((n_d, n_c), np.nan)
for t,d in enumerate(days):
    for c,q in mkt[d].items():
        j = ci[c]
        C[t,j] = q.get("close"); A[t,j] = float(q.get("amount") or 0)*1000.0
# 主板过滤
keep = np.array([not c[:3] in ("688","689","300","301") and not c.startswith(("8","4","920")) for c in codes])
C = C[:, keep]; A = A[:, keep]

def roll_high_prev(mat, n):
    """前 n 日（不含当日）最高"""
    out = np.full_like(mat, np.nan)
    for t in range(n, mat.shape[0]):
        out[t] = np.nanmax(mat[t-n:t], axis=0)
    return out
def roll_high_fwd(mat, n):
    """未来 n 日（不含当日）最高"""
    out = np.full_like(mat, np.nan)
    for t in range(mat.shape[0]-n):
        out[t] = np.nanmax(mat[t+1:t+1+n], axis=0)
    return out

# 上证
import numpy as np
from engine.v7_index import load_sse
icl_arr,_,_ = load_sse(days)
icl = np.array(icl_arr, dtype=float)
sse_fwd20 = np.full(n_d, np.nan)
for t in range(n_d-20):
    if np.isfinite(icl[t]) and np.isfinite(icl[t+20]): sse_fwd20[t] = (icl[t+20]/icl[t]-1)*100

def study(win, label):
    H = roll_high_prev(C, win)
    newhigh = np.isfinite(H) & np.isfinite(C) & (C > H)
    # 每个股票：最近一次创新高日；D = t - last
    last = np.full(C.shape[1], -1)
    D = np.full(C.shape, np.nan)
    for t in range(n_d):
        last = np.where(newhigh[t], t, last)
        D[t] = np.where(last >= 0, t - last, np.nan)
    F20max = roll_high_fwd(C, 20)
    F10max = roll_high_fwd(C, 10)
    fwd20 = np.full_like(C, np.nan); fwd10 = np.full_like(C, np.nan)
    fwd20[:-20] = C[20:]/C[:-20]-1
    fwd10[:-10] = C[10:]/C[:-10]-1
    valid = np.isfinite(C) & np.isfinite(A) & (A >= 1.25e8) & np.isfinite(F20max) & np.isfinite(fwd20)
    tgrid = np.arange(n_d)[:,None]
    base_valid = valid & (tgrid >= 60) & (tgrid < n_d-20)
    # A) 调整中：D>=3 且 close<H
    maskA = base_valid & np.isfinite(D) & (D >= 3) & np.isfinite(H)
    def bucket_stats(mask, key, val):
        rows = []
        edges = [(3,5),(6,10),(11,20),(21,40),(41,60),(61,120),(121,10**9)]
        for lo,hi in edges:
            m = mask & (D >= lo) & (D <= hi)
            n = int(m.sum())
            if n < 200: continue
            v = val[m]; v = v[np.isfinite(v)]
            rows.append({"bucket": f"{lo}-{hi if hi<10**8 else '∞'}", "n": int(v.size),
                         "mean_pct": round(float(np.mean(v))*100,2),
                         "median_pct": round(float(np.median(v))*100,2),
                         "win_rate_pct": round(float(np.mean(v>0))*100,1)})
        return rows
    rowsA = bucket_stats(maskA, "D", fwd20)
    # 相对上证超额
    rel = fwd20*100 - sse_fwd20[:,None]
    rowsA_rel = bucket_stats(maskA, "D", rel/100.0)
    # B) 突破：创 win 日新高，且距上次新高的间隔 Dprev（需要上一次新高存在）
    last_prev = np.full(C.shape[1], -1)
    Dprev = np.full(C.shape, np.nan)
    for t in range(n_d):
        Dprev[t] = np.where((last_prev >= 0) & newhigh[t], t - last_prev, np.nan)
        last_prev = np.where(newhigh[t], t, last_prev)
    maskB = base_valid & np.isfinite(Dprev) & (Dprev >= 3)
    rowsB = []
    edges = [(3,5),(6,10),(11,20),(21,40),(41,60),(61,120),(121,10**9)]
    for lo,hi in edges:
        m = maskB & (Dprev >= lo) & (Dprev <= hi)
        n = int(m.sum())
        if n < 200: continue
        v = F10max[m]/C[m]-1; v = v[np.isfinite(v)]
        v20 = fwd20[m]; v20 = v20[np.isfinite(v20)]
        rowsB.append({"bucket": f"{lo}-{hi if hi<10**8 else '∞'}", "n": int(v.size),
                      "fwd10_max_gain_pct": round(float(np.mean(v))*100,2),
                      "fwd20_ret_mean_pct": round(float(np.mean(v20))*100,2),
                      "fwd20_ret_median_pct": round(float(np.median(v20))*100,2)})
    # 相关系数（调整中样本 D vs 未来20日 max gain / 收益）
    mA = maskA
    dd = D[mA]; mg = (F20max[mA]/C[mA]-1)
    ok = np.isfinite(dd) & np.isfinite(mg)
    from scipy.stats import spearmanr
    rho_max = spearmanr(dd[ok], mg[ok]).statistic
    f20 = fwd20[mA]; ok2 = np.isfinite(f20)
    rho_ret = spearmanr(dd[ok2], f20[ok2]).statistic
    print(f"\n=== {label} ===")
    print("A 调整中样本（D=距上次20日新高天数）→ 未来20日持有收益：")
    for r in rowsA: print(" ", r)
    print("A' 相对上证超额：")
    for r in rowsA_rel: print(" ", r)
    print("B 突破后（Dprev=距上次新高间隔；突破日创 win 日新高）：")
    for r in rowsB: print(" ", r)
    print(f"Spearman(D, 未来20日最大涨幅)={rho_max:.3f} | Spearman(D, 未来20日持有收益)={rho_ret:.3f} | n={int(ok.sum())}")
    return {"label":label,"adjust_hold":rowsA,"adjust_excess":rowsA_rel,"breakout":rowsB,
            "rho_max_gain":round(float(rho_max),3),"rho_fwd20":round(float(rho_ret),3)}

res = [study(20,"20日高点口径"), study(60,"60日高点口径")]
(ROOT/"reports/adjust_duration_study.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
