#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Deep 时序排序模型 v2：截面 listwise Top1/ListNet 损失 + 5 seed 集成 + 近端加权。

与 v1 (llm_deep/deep_model.py) 的差别：
1. 训练样本：候选分布扩到 2.35 万行（2022-2025；pt1 生产同分布 + pt3 超集增广）；
2. 损失：候选池/抽样截面的 listwise softmax（直接优化"当日挑中赢家"），
   不再只用横截面 rank 的 MSE；
3. 集成：每折 5 个 seed，逐日 z-score 平均；
4. 近端加权/滚动：按「日」加权 0.5^((距折末交易日)/half_life)，或只用最近 N 日；
5. 严格 PIT：预训练/微调标签窗口 t+1+3 <= 折末（t <= e-5）。

用法：
  python model_v2.py --fold 2026 --variant mw --seeds 5
"""
from __future__ import annotations

import argparse
import pickle
import time
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

ROOT = Path(r"E:/quant-dragon")
V2 = ROOT / "research/selection_lab/llm_deep_v2"
PANEL = ROOT / "research/selection_lab/llm_deep/panel.pkl"
CAND = V2 / "cand_v2.pkl"
OUT = V2 / "deep_preds_v2.pkl"

FOLDS = [("2025H1", "20241231", "20250101", "20250630"),
         ("2025H2", "20250630", "20250701", "20251231"),
         ("2026", "20251231", "20260101", "20261127")]
torch.set_num_threads(8)


class Net(nn.Module):
    def __init__(self, nseq=8, nstat=12, nctx=11, H=64):
        super().__init__()
        self.conv = nn.Sequential(
            nn.Conv1d(nseq, H, 3, padding=1), nn.BatchNorm1d(H), nn.GELU(),
            nn.Conv1d(H, H, 3, padding=1), nn.BatchNorm1d(H), nn.GELU())
        self.gru = nn.GRU(H, H, batch_first=True)
        self.att = nn.Linear(H, 1)
        self.sm = nn.Sequential(nn.Linear(nstat, 64), nn.LayerNorm(64), nn.GELU())
        self.cm = nn.Sequential(nn.Linear(nctx, 32), nn.GELU())
        self.merge = nn.Sequential(nn.Linear(2 * H + 64 + 32, 128), nn.GELU(), nn.Dropout(0.15))
        self.score = nn.Linear(128, 3)   # listwise 排序分（h=1/2/3），无界
        self.dir = nn.Linear(128, 3)     # 方向分类（超额>0）

    def forward(self, s, st, cx):
        h = self.conv(s.transpose(1, 2)).transpose(1, 2)
        o, _ = self.gru(h)
        a = torch.softmax(self.att(o).squeeze(-1), dim=1).unsqueeze(-1)
        z = torch.cat([(o * a).sum(1), o[:, -1], self.sm(st), self.cm(cx)], 1)
        z = self.merge(z)
        return self.score(z), self.dir(z)


def _seg_logsoftmax(s, seg, nseg):
    """向量化分段 log-softmax（seg: (N,) 段号）。返回 (N,3)。"""
    out = []
    for k in range(3):
        x = s[:, k]
        xmax = torch.full((nseg,), -1e30).scatter_reduce(0, seg, x, reduce="amax",
                                                         include_self=False)
        e = torch.exp(x - xmax[seg])
        den = torch.zeros(nseg).index_add_(0, seg, e)
        out.append(x - xmax[seg] - torch.log(den[seg].clamp_min(1e-30)))
    return torch.stack(out, 1)


def combined_loss(score, logit, R, Wt, D, mw, Wb=None, seg=None, nseg=None,
                   z=1.0, zw=1.0, bce_w=0.4, lw_w=0.25):
    """主损失 = 横截面 rank 回归 MSE（v1 验证有效）+ BCE 方向；辅助 = listwise Top1。"""
    mse = (mw[:, None] * (torch.tanh(score) - R) ** 2).sum() / (3.0 * mw.sum())
    logp = _seg_logsoftmax(score, seg, nseg)
    lw = -(Wt * logp).sum() / (3.0 * z)
    bce = _bce(logit, D, Wb, zw)
    return mse + lw_w * lw + bce_w * bce, float(mse), float(lw)


def _bce(logit, D, Wb, zw):
    bce = F.binary_cross_entropy_with_logits(logit, D, reduction="none").mean(-1)
    return (Wb * bce).sum() / (3.0 * zw) if Wb is not None else bce.mean()


def listwise_loss(score, logit, Wt, D, Wb=None, seg=None, nseg=None, z=1.0, zw=1.0,
                  bce_w=0.15):
    """Wt: 每行 listwise 权重（= 当日归一化目标 Q × 增广折扣 × 日权重）；
    z:  Σ_i Wt_i（每日目标和为 1 ⇒ z≈有效天数）；Wb: BCE 的每行权重，zw=Σ Wb。"""
    logp = _seg_logsoftmax(score, seg, nseg)
    lw = -(Wt * logp).sum() / (3.0 * z)
    bce = _bce(logit, D, Wb, zw)
    return lw + bce_w * bce, float(lw), float(bce)


# ---------------- 数据 ----------------
def load_panel():
    t0 = time.time()
    panel = pickle.loads(PANEL.read_bytes())
    cand = pickle.loads(CAND.read_bytes())
    R = panel["R"]
    # W[t-19, c] = R[t-19:t+1, c] 的 (8,20) 视图（沿时间轴滑窗）
    W = np.lib.stride_tricks.sliding_window_view(R, 20, axis=0)   # (nd-19, nc, 8, 20)
    assert W.shape[0] == R.shape[0] - 19, W.shape
    print(f"[data] panel loaded {time.time()-t0:.0f}s R={R.shape} W={W.shape}", flush=True)
    return panel, cand, W


def windows(W, code, day):
    w = W[day - 19, code]                       # (N,8,20)
    return np.ascontiguousarray(w.transpose(0, 2, 1)).astype(np.float32)


def global_rank(panel, W):
    """全市场横截面 rank pct（v1 验证过的目标口径）：每日在「窗口+标签完整」的全市场票里排名。"""
    R = panel["R"]; STAT = panel["STAT"]; EX = panel["EX"]
    nd, nc, _ = R.shape
    isf = np.isfinite(R).all(-1).astype(np.float64)
    cs = np.concatenate([np.zeros((1, nc)), np.cumsum(isf, axis=0)], 0)
    out = {}
    for h in (1, 2, 3):
        G = np.full((nd, nc), np.nan, np.float32)
        for t in range(19, nd):
            ok = ((cs[t + 1] - cs[t - 19]) >= 20) & np.isfinite(STAT[t]).all(-1)                  & np.isfinite(EX[h][t])
            idx = np.flatnonzero(ok)
            if len(idx) < 50:
                continue
            r = np.argsort(np.argsort(EX[h][t][idx]))
            G[t, idx] = ((r + 0.5) / len(idx)).astype(np.float32)
        out[h] = G
    return out


def day_targets(d, c, G, EX, rho=2.0):
    """R=全市场 rank pct 目标（[-1,1]）；Q=当日池内基于全市场 pct 的 listwise 目标；
    D=超额方向。全市场 rank 让目标平滑且信噪比高（v1 已证）。"""
    n = len(d)
    Q = np.zeros((n, 3), np.float32); D = np.zeros((n, 3), np.float32)
    R = np.zeros((n, 3), np.float32)
    st = np.flatnonzero(np.r_[True, d[1:] != d[:-1]])
    en = np.r_[st[1:], n]
    seg = np.repeat(np.arange(len(st)), en - st).astype(np.int64)
    for a, b in zip(st, en):
        t = d[a]
        for k, h in enumerate((1, 2, 3)):
            v = EX[h][t][c[a:b]]
            g = G[h][t][c[a:b]]
            m = np.isfinite(v) & np.isfinite(g)
            if m.sum() > 1:
                pct = g[m].astype(np.float64)
                q = np.exp((pct - pct.max()) * rho)
                col = Q[a:b, k]; col[m] = (q / q.sum()).astype(np.float32)
                Q[a:b, k] = col
                colR = R[a:b, k]; colR[m] = (2.0 * pct - 1.0).astype(np.float32)
                R[a:b, k] = colR
            D[a:b, k] = np.where(np.isfinite(v), (v > 0).astype(np.float32), 0.0)
    return Q, D, R, seg, len(st)


def build_pretrain(panel, cand, W, G, tr_end, codes_per_day=200, seed=7, max_days=None):
    """全市场横截面预训练样本：每日随机 200 只（窗口/标签完整）+ 当日候选。"""
    days = panel["days"]; R = panel["R"]; STAT = panel["STAT"]; CTX = panel["CTX"]; EX = panel["EX"]
    nd, nc, _ = R.shape
    e = int(np.searchsorted(days, tr_end))
    t_last = e - 5                       # 严格：t+1+3 <= e-1
    rng = np.random.default_rng(seed)
    isf = np.isfinite(R).all(-1).astype(np.float32)   # (nd,nc) 当日 8 通道全有效
    cs = np.concatenate([np.zeros((1, nc), np.float64),
                         np.cumsum(isf, axis=0, dtype=np.float64)], 0)
    tr = cand["train"]
    cand_by_day = {}
    for d, c in zip(tr["day"], tr["code"]):
        cand_by_day.setdefault(int(d), []).append(int(c))
    rows_d, rows_c = [], []
    for t in range(19, t_last + 1):
        nb = cs[t + 1] - cs[t - 19]          # (nc,) 20 日窗口内 8 通道全有效的天数
        wk = nb >= 20
        fin = (np.isfinite(STAT[t]).all(-1) & np.isfinite(EX[1][t])
               & np.isfinite(EX[2][t]) & np.isfinite(EX[3][t]))
        ok = np.where(wk & fin)[0]
        if len(ok) < 60:
            continue
        n = min(codes_per_day, len(ok))
        pick = ok if n >= len(ok) else rng.choice(ok, n, replace=False)
        cnd = np.asarray(cand_by_day.get(t, ()), np.int64)
        cnd = cnd[wk[cnd]] if len(cnd) else cnd      # 候选也必须 20 日窗口完整
        cl = np.union1d(np.asarray(pick, np.int64), cnd)
        rows_d.append(np.full(len(cl), t, np.int64)); rows_c.append(cl)
    day = np.concatenate(rows_d); code = np.concatenate(rows_c)
    if max_days:
        m = day >= (t_last - max_days)
        day, code = day[m], code[m]
    Xs = windows(W, code, day)
    Xst = (STAT[day, code] * 2 - 1).astype(np.float32)
    mu, sd = CTX.mean(0), CTX.std(0) + 1e-6
    Xctx = ((CTX[day] - mu) / sd).astype(np.float32)
    Q, D, R, seg, nseg = day_targets(day, code, G, EX)
    # 预训练样本权重：当日候选行 ×3（v1 做法，让模型更关注候选分布）
    tr_ = cand["train"]
    cset = set(zip(tr_["day"].tolist(), tr_["code"].tolist()))
    mw = np.asarray([3.0 if (dd, cc) in cset else 1.0
                     for dd, cc in zip(day.tolist(), code.tolist())], np.float32)
    print(f"[pre] rows={len(day)} days={nseg} Xs={Xs.shape}", flush=True)
    return dict(Xs=Xs, Xst=Xst, Xctx=Xctx, day=day, code=code, R=R, wt=Q, D=D, seg=seg,
                nseg=nseg, mw=mw, wb=None,
                z=float(nseg), zw=1.0, mu=mu, sd=sd)


def build_ft(cand, panel, W, G, tr_end, mu, sd, variant="mw", halflife=180, recent_days=252):
    """折内候选样本：pt1 权重 1.0 / pt3 增广 0.35；mw=近端日加权；recent=滚动窗口。"""
    days = panel["days"]; STAT = panel["STAT"]; CTX = panel["CTX"]; EX = panel["EX"]
    tr = cand["train"]
    e = int(np.searchsorted(days, tr_end))
    d = tr["day"]; c = tr["code"]
    keep = (d <= e - 5) & (d >= 19)
    keep &= (np.isfinite(EX[1][d, c]) & np.isfinite(EX[2][d, c]) & np.isfinite(EX[3][d, c]))
    if variant == "recent":
        keep &= d >= (e - recent_days)
    ix = np.flatnonzero(keep)
    d = d[ix]; c = c[ix]; rw = np.where(tr["is_pt1"][ix] > 0.5, 1.0, 0.35).astype(np.float32)
    order = np.argsort(d, kind="stable")
    d = d[order]; c = c[order]; rw = rw[order]
    if variant == "mw":
        wd = np.maximum(0.05, 0.5 ** ((e - 1 - d) / float(halflife))).astype(np.float32)
    else:
        wd = np.ones(len(d), np.float32)
    Xs = windows(W, c, d)
    okw = np.isfinite(Xs).all((1, 2)) & np.isfinite(STAT[d, c]).all(1)
    d = d[okw]; c = c[okw]; rw = rw[okw]; wd = wd[okw]; Xs = Xs[okw]
    Xst = (STAT[d, c] * 2 - 1).astype(np.float32)
    Xctx = ((CTX[d] - mu) / sd).astype(np.float32)
    Q, D, R, seg, nseg = day_targets(d, c, G, EX)
    a = (rw * wd).astype(np.float32)            # 每行放缩（增广折扣 × 日权重）
    wt = Q * a[:, None]                         # listwise 权重
    z = float(wt[:, 0].sum())                   # = Σ_d wd_d * 当日加权质量
    wb = a / max(float(a.sum()), 1e-9)          # BCE 权重（按日/行归一）
    mw = (a / max(float(a.mean()), 1e-9)).astype(np.float32)   # 排序回归权重（均值为 1）
    print(f"[ft] variant={variant} rows={len(d)} days={nseg} pt1={int((rw>0.5).sum())} "
          f"z={z:.0f}", flush=True)
    return dict(Xs=Xs, Xst=Xst, Xctx=Xctx, day=d, R=R, wt=wt.astype(np.float32), D=D,
                seg=seg, nseg=nseg, mw=mw, wb=wb.astype(np.float32), z=z, zw=1.0)


def _batch_ranges(nseg, bs_days, seed, ep):
    rng = np.random.default_rng(seed * 10007 + ep)
    idx = rng.permutation(nseg)
    out = []
    for i in range(0, nseg, bs_days):
        out.append(np.sort(idx[i:i + bs_days]))
    return out


def train(tr, seed, epochs, lr, bs_days, verbose=True):
    torch.manual_seed(seed); np.random.seed(seed)
    net = Net()
    opt = torch.optim.AdamW(net.parameters(), lr=lr, weight_decay=1e-4)
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=max(1, epochs))
    Xs_t = torch.tensor(tr["Xs"]); Xst_t = torch.tensor(tr["Xst"]); Xctx_t = torch.tensor(tr["Xctx"])
    Wt_t = torch.tensor(tr["wt"]); D_t = torch.tensor(tr["D"])
    R_t = torch.tensor(tr["R"]); mw_t = torch.tensor(tr["mw"])
    Wb_t = torch.tensor(tr["wb"]) if tr["wb"] is not None else None
    seg = tr["seg"]
    starts = np.flatnonzero(np.r_[True, seg[1:] != seg[:-1]])
    ends = np.r_[starts[1:], len(seg)]
    for ep in range(epochs):
        net.train()
        tot = 0.0
        for sel in _batch_ranges(len(starts), bs_days, seed, ep):
            a = starts[sel[0]]; b = ends[sel[-1]]
            sel_seg = np.isin(seg[a:b], sel)
            idx = np.flatnonzero(sel_seg) + a
            # 重新计算这批的段号映射
            sg = np.searchsorted(sel, seg[idx])
            opt.zero_grad()
            s, lg = net(Xs_t[idx], Xst_t[idx], Xctx_t[idx])
            loss, mse, lw = combined_loss(s, lg, R_t[idx], Wt_t[idx], D_t[idx], mw_t[idx],
                                          Wb=(Wb_t[idx] if Wb_t is not None else None),
                                          seg=torch.tensor(sg), nseg=len(sel),
                                          z=tr["z"], zw=tr["zw"])
            loss.backward()
            nn.utils.clip_grad_norm_(net.parameters(), 2.0)
            opt.step()
            tot += mse * len(idx)
        sched.step()
        if verbose:
            print(f"[ep{ep}] rank_mse={tot/max(len(seg),1):.4f}", flush=True)
    net.eval()
    return net


def predict(net, Xs, Xst, Xctx, bs=8192):
    outs_s, outs_d = [], []
    with torch.no_grad():
        for i in range(0, len(Xs), bs):
            j = slice(i, i + bs)
            s, lg = net(torch.tensor(Xs[j]), torch.tensor(Xst[j]), torch.tensor(Xctx[j]))
            outs_s.append(s.numpy()); outs_d.append(torch.sigmoid(lg).numpy())
    return np.concatenate(outs_s), np.concatenate(outs_d)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fold", default="all")
    ap.add_argument("--variant", default="mw", choices=["mw", "recent", "plain"])
    ap.add_argument("--seeds", type=int, default=5)
    ap.add_argument("--pre-epochs", type=int, default=5)
    ap.add_argument("--ft-epochs", type=int, default=8)
    ap.add_argument("--halflife", type=float, default=180)
    ap.add_argument("--recent-days", type=int, default=252)
    ap.add_argument("--codes-per-day", type=int, default=200)
    ap.add_argument("--max-days", type=int, default=0)
    ap.add_argument("--out", default=str(OUT))
    args = ap.parse_args()

    t0 = time.time()
    panel, cand, W = load_panel()
    days = panel["days"]; STAT = panel["STAT"]; CTX = panel["CTX"]; EX = panel["EX"]
    G = global_rank(panel, W)
    print("[data] global rank ready", flush=True)
    outp = Path(args.out)
    preds = pickle.loads(outp.read_bytes()) if outp.exists() else {}
    folds = [f for f in FOLDS if args.fold == "all" or f[0] == args.fold]
    for name, tr_end, ts, te in folds:
        pre = build_pretrain(panel, cand, W, G, tr_end, codes_per_day=args.codes_per_day,
                             seed=7, max_days=(args.max_days or None))
        ft = build_ft(cand, panel, W, G, tr_end, pre["mu"], pre["sd"], variant=args.variant,
                      halflife=args.halflife, recent_days=args.recent_days)
        test = cand["test"]
        i_ts = int(np.searchsorted(days, ts)); i_te = int(np.searchsorted(days, te, side="right")) - 1
        tix = np.flatnonzero((test["day"] >= i_ts) & (test["day"] <= i_te))
        Xs = windows(W, test["code"][tix], test["day"][tix])
        Xst = (STAT[test["day"][tix], test["code"][tix]] * 2 - 1).astype(np.float32)
        Xctx = ((CTX[test["day"][tix]] - pre["mu"]) / pre["sd"]).astype(np.float32)
        print(f"\n===== fold {name} variant={args.variant} pre={len(pre['day'])} "
              f"ft={len(ft['day'])} test={len(tix)} {time.time()-t0:.0f}s =====", flush=True)
        base = train(pre, seed=7, epochs=args.pre_epochs, lr=1.5e-3, bs_days=8)
        del pre
        seed_scores = []
        for si in range(args.seeds):
            s0 = 100 + si
            net = train(ft, seed=s0, epochs=args.ft_epochs, lr=3e-4, bs_days=32, verbose=(si == 0))
            sc, pb = predict(net, Xs, Xst, Xctx)
            seed_scores.append({"score": sc, "prob": pb})
            print(f"  [seed {s0}] done {time.time()-t0:.0f}s", flush=True)
        key = f"{name}|{args.variant}"
        preds[key] = {"idx": tix, "seeds": seed_scores, "fold": name, "variant": args.variant,
                      "tr_end": tr_end, "ts": ts, "te": te,
                      "n_pre": int(len(ft["day"])), "n_ft": int(len(ft["day"])),
                      "n_seeds": args.seeds, "elapsed_s": round(time.time() - t0, 1),
                      "n_pre_rows": int(ft["z"])}
        outp.write_bytes(pickle.dumps(preds, protocol=4))
        print(f"[fold] {name} saved {time.time()-t0:.0f}s", flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
