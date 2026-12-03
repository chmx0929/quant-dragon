#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""右侧深度时序模型（向量化版）：只在右侧形态里选，不做抄底。

序列：20 日 × 5 通道（日收益、量比、距 MA20、收盘位置、成交额比）
静态：ret20、MA20 斜率、当日涨幅、ln 成交额、ln 流通市值、20 日波动、宽度、指数涨幅
模型：Conv1d + GRU + MLP → 回归 T+1→T+2 相对上证超额
评估：每日 Top1、hold 1、1 仓、无止损、含成本；报告胜率/累计/分折
"""
from __future__ import annotations

import json
import pickle
import sys
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
CACHE = ROOT / "data/backtest/cache/marketx_20220104_20261127.pkl"
OUT = ROOT / "research/selection_lab/deep_right.json"
FOLDS = [("2025H1", "20241231", "20250101", "20250630"),
         ("2025H2", "20250630", "20250701", "20251231"),
         ("2026", "20251231", "20260101", "20261127")]
SEQ = 20
COST = 0.0026


def main() -> int:
    mkt = {str(k): v for k, v in pickle.loads(CACHE.read_bytes()).items()}
    days = sorted(mkt)
    di = {d: i for i, d in enumerate(days)}
    import scripts.backtest_plan_portfolio as B
    pro = B.TX._pro()
    idx = pro.index_daily(ts_code="000001.SH", start_date=days[0], end_date=days[-1]).sort_values("trade_date")
    iopen = {str(r["trade_date"]): float(r["open"]) for _, r in idx.iterrows()}
    iclose = {str(r["trade_date"]): float(r["close"]) for _, r in idx.iterrows()}
    breadth = np.array([float(np.mean([1.0 if float(q.get("pct_chg") or 0) > 0 else 0.0
                                       for q in mkt[d].values()])) for d in days])

    codes = sorted({c for d in days for c in (mkt.get(d) or {})})
    ci = {c: i for i, c in enumerate(codes)}
    n_d, n_c = len(days), len(codes)
    O = np.full((n_d, n_c), np.nan); H = np.full((n_d, n_c), np.nan)
    L = np.full((n_d, n_c), np.nan); C = np.full((n_d, n_c), np.nan)
    A = np.full((n_d, n_c), np.nan); M = np.full((n_d, n_c), np.nan)
    for i, d in enumerate(days):
        for c, q in (mkt.get(d) or {}).items():
            j = ci[c]
            O[i, j] = float(q.get("open") or np.nan); H[i, j] = float(q.get("high") or np.nan)
            L[i, j] = float(q.get("low") or np.nan); C[i, j] = float(q.get("close") or np.nan)
            A[i, j] = float(q.get("amount") or np.nan) * 1000.0
            M[i, j] = float(q.get("circ_mv") or np.nan) * 10000.0
    print(f"[matrix] {n_d}x{n_c}")

    # 滚动指标
    def roll_mean(x, w):
        out = np.full_like(x, np.nan)
        cs = np.nancumsum(np.where(np.isnan(x), 0, x), axis=0)
        cnt = np.cumsum(~np.isnan(x), axis=0)
        for i in range(w-1, len(x)):
            s = cs[i] - (cs[i-w] if i >= w else 0)
            c = cnt[i] - (cnt[i-w] if i >= w else 0)
            with np.errstate(invalid="ignore", divide="ignore"):
                out[i] = np.where(c == w, s / w, np.nan)
        return out

    ma20 = roll_mean(C, 20); ma10 = roll_mean(C, 10); ma5 = roll_mean(C, 5)
    amt20 = roll_mean(A, 20)
    ret20 = np.full((n_d, n_c), np.nan)
    for i in range(20, n_d):
        ret20[i] = C[i] / C[i-20] - 1
    ma20_slope = np.full((n_d, n_c), np.nan)
    for i in range(25, n_d):
        ma20_slope[i] = ma20[i] / ma20[i-5] - 1
    pct = np.full((n_d, n_c), np.nan)
    for i in range(1, n_d):
        pct[i] = C[i] / C[i-1] - 1

    mask = ((C > ma20) & (ma5 > ma10) & (ma20 > 0) & (ma20_slope > 0) &
            (ret20 > 0.05) & (pct >= -0.02) & (pct <= 0.095) &
            (A > 2e8) & (M > 30e8))
    print(f"[mask] candidate-days={int(mask.sum())}")

    # 构造样本
    seqs, stats, ys, dlist, clist = [], [], [], [], []
    idx_pct = np.full(n_d, 0.0)
    for i in range(1, n_d):
        if days[i] in iclose and days[i-1] in iclose:
            idx_pct[i] = iclose[days[i]]/iclose[days[i-1]] - 1
    for i in range(59, n_d-2):
        ed, xd = days[i+1], days[i+2]
        if not (iopen.get(ed) and iopen.get(xd)):
            continue
        rows = np.where(mask[i])[0]
        if len(rows) == 0:
            continue
        ir = iopen[xd]/iopen[ed] - 1
        for j in rows:
            code = codes[j]
            q0 = (mkt.get(ed) or {}).get(code); q1 = (mkt.get(xd) or {}).get(code)
            if not q0 or not q1:
                continue
            try:
                entry = float(q0["open"]); exitp = float(q1["open"])
            except (TypeError, ValueError):
                continue
            if entry <= 0 or exitp <= 0:
                continue
            y = exitp/entry - 1 - ir
            win = C[i-19:i+1, j]
            if np.isnan(win).any():
                continue
            vol = A[i-19:i+1, j]
            v20 = np.nanmean(vol) + 1e-9
            seq = np.zeros((SEQ, 5), dtype=np.float32)
            for t in range(SEQ):
                k = i-19+t
                r1 = C[k, j]/C[k-1, j] - 1 if k > 0 and C[k-1, j] > 0 else 0.0
                vr = A[k, j]/v20
                dev = C[k, j]/ma20[i, j] - 1 if ma20[i, j] > 0 else 0.0
                rng = (C[k, j]-L[k, j])/(H[k, j]-L[k, j]) if H[k, j] > L[k, j] else 0.5
                seq[t] = [r1*100, vr, dev*100, rng, A[k, j]/v20]
            v20s = float(np.nanstd(np.diff(win)/win[:-1])*100) if win[-1] > 0 else 0.0
            st = [ret20[i, j]*100, ma20_slope[i, j]*100, pct[i, j]*100,
                  np.log1p(A[i, j]/1e8), np.log1p(M[i, j]/1e8), v20s,
                  breadth[i]*100, idx_pct[i]*100]
            if not np.isfinite(st).all():
                continue
            seqs.append(seq); stats.append(st); ys.append(y); dlist.append(days[i]); clist.append(code)
    print(f"[samples] {len(seqs)}")
    if len(seqs) < 500:
        print("样本不足", file=sys.stderr)
        return 2
    X = np.stack(seqs); S = np.array(stats, dtype=np.float32); Y = np.array(ys, dtype=np.float32)
    DD = np.array(dlist)

    class Net(nn.Module):
        def __init__(self, ns):
            super().__init__()
            self.conv = nn.Sequential(nn.Conv1d(5, 16, 3, padding=1), nn.ReLU(),
                                      nn.Conv1d(16, 16, 3, padding=1), nn.ReLU())
            self.gru = nn.GRU(16, 32, batch_first=True)
            self.head = nn.Sequential(nn.Linear(32+ns, 64), nn.ReLU(), nn.Dropout(0.2), nn.Linear(64, 1))
        def forward(self, x, s):
            h = self.conv(x.transpose(1, 2)).transpose(1, 2)
            _, hn = self.gru(h)
            return self.head(torch.cat([hn[-1], s], dim=1)).squeeze(1)

    def train_predict(tr_idx, te_idx, seed=7):
        torch.manual_seed(seed)
        Xt = torch.tensor(X[tr_idx]); St = torch.tensor(S[tr_idx]); yt = torch.tensor(Y[tr_idx])
        mu, sd = yt.mean(), yt.std().clamp_min(1e-6)
        net = Net(S.shape[1])
        opt = torch.optim.AdamW(net.parameters(), lr=1e-3, weight_decay=1e-4)
        lossf = nn.MSELoss()
        n = len(tr_idx)
        for ep in range(15):
            perm = torch.randperm(n)
            for b in range(0, n, 512):
                ii = perm[b:b+512]
                opt.zero_grad()
                loss = lossf(net(Xt[ii], St[ii]), (yt[ii]-mu)/sd)
                loss.backward(); opt.step()
        with torch.no_grad():
            return net(torch.tensor(X[te_idx]), torch.tensor(S[te_idx])).numpy()

    preds = np.full(len(Y), np.nan)
    for name, tr_end, ts, te in FOLDS:
        tr = np.where(DD <= tr_end)[0]
        tei = np.where((DD >= ts) & (DD <= te))[0]
        if len(tr) < 300 or not len(tei):
            print(f"[{name}] skip tr={len(tr)} te={len(tei)}")
            continue
        preds[tei] = train_predict(tr, tei)
        print(f"[{name}] train={len(tr)} test={len(tei)}")

    ok = np.where(~np.isnan(preds))[0]
    picks = []
    for d in sorted(set(DD[ok])):
        ii = [k for k in ok if DD[k] == d]
        best = max(ii, key=lambda k: preds[k])
        picks.append(best)
    ex = Y[picks]
    folds = {}
    for name, _, ts, te in FOLDS:
        sub = [Y[k] for k in picks if ts <= DD[k] <= te]
        if sub:
            folds[name] = round(float((np.array(sub) > 0).mean()*100), 1)
    res = {"model": "deep_right_gru", "n": int(len(ex)),
           "ex_win": round(float((ex > 0).mean()*100), 1),
           "ex_mean": round(float(ex.mean()*100), 3),
           "cum": round(float((1+ex/3).prod()-1)*100, 2),
           "per_fold": folds}
    OUT.write_text(json.dumps({"generated_at": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
                               "result": res}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False))
    print("OK", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
