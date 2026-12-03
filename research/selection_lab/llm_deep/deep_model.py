#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""深度时序排序模型 v2：全市场预训练 + 候选分布微调（多任务 h=1/2/3）。

为什么要两段：
- 直接在全市场样本上训练的模型，在「候选票」这个窄分布上排序能力会被冲淡；
- 直接只在 2024+ 的 7 千条候选上训练，样本又太少（既有 deep_* 实验的瓶颈）；
→ 先在 2022 起全市场横截面上学习通用的多周期相对强弱结构（预训练），
  再在训练折内的候选样本上微调（学习候选分布），最后对测试折候选排序。

防未来函数：预训练标签 t+4 <= 折末；微调只用折末前候选；早停只用折内最后一段候选日。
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
from scipy.stats import rankdata

ROOT = Path(r"E:/quant-dragon")
PANEL = ROOT / "research/selection_lab/llm_deep/panel.pkl"
PREDS = ROOT / "research/selection_lab/llm_deep/deep_preds.pkl"
FOLDS = [("2025H1", "20241231", "20250101", "20250630"),
         ("2025H2", "20250630", "20250701", "20251231"),
         ("2026", "20251231", "20260101", "20261127")]
torch.set_num_threads(8)


class Net(nn.Module):
    def __init__(self, nseq=8, nstat=12, nctx=11, H=48):
        super().__init__()
        self.conv = nn.Sequential(
            nn.Conv1d(nseq, H, 3, padding=1), nn.BatchNorm1d(H), nn.GELU(),
            nn.Conv1d(H, H, 3, padding=1), nn.BatchNorm1d(H), nn.GELU())
        self.gru = nn.GRU(H, H, batch_first=True)
        self.att = nn.Linear(H, 1)
        self.sm = nn.Sequential(nn.Linear(nstat, 48), nn.LayerNorm(48), nn.GELU())
        self.cm = nn.Sequential(nn.Linear(nctx, 24), nn.GELU())
        self.merge = nn.Sequential(nn.Linear(2 * H + 48 + 24, 128), nn.GELU(), nn.Dropout(0.2))
        self.reg = nn.Linear(128, 3)
        self.cls = nn.Linear(128, 3)

    def forward(self, s, st, cx):
        h = self.conv(s.transpose(1, 2)).transpose(1, 2)
        o, _ = self.gru(h)
        a = torch.softmax(self.att(o).squeeze(-1), dim=1).unsqueeze(-1)
        z = torch.cat([(o * a).sum(1), o[:, -1], self.sm(st), self.cm(cx)], 1)
        z = self.merge(z)
        return torch.tanh(self.reg(z)), self.cls(z)


def _loss(reg, logit, yr, ys, w):
    tot = 0.0; ws = w.sum()
    for k in range(3):
        tot = tot + ((w * (reg[:, k] - yr[:, k]) ** 2).sum() / ws
                     + 0.4 * (w * F.binary_cross_entropy_with_logits(logit[:, k], ys[:, k], reduction="none")).sum() / ws)
    return tot / 3.0


def _day_index(days):
    return {d: i for i, d in enumerate(days)}


def _rank_targets(EX, t, ok, cl, k, h):
    vv = EX[h][t][ok]; m2 = np.isfinite(vv)
    if m2.sum() <= 10:
        return np.zeros(len(cl), np.float32)
    rk = rankdata(vv[m2]); pct = (rk - 0.5) / m2.sum()
    mp = {int(c): float(p) for c, p in zip(ok[m2], pct)}
    return np.asarray([2.0 * mp.get(int(c), 0.5) - 1.0 for c in cl], np.float32)


def build_broad(panel, tr_end, codes_per_day=200, seed=7):
    days = panel["days"]; R = panel["R"]; EX = panel["EX"]; STAT = panel["STAT"]; CTX = panel["CTX"]
    cd = panel["cand_day"]; cc = panel["cand_code"]
    nd, ncode, _ = R.shape
    e = np.searchsorted(days, tr_end)
    isf = np.isfinite(R).astype(np.float32)
    cs = np.concatenate([np.zeros((1, ncode, 8), np.float64), np.cumsum(isf, axis=0, dtype=np.float64)], 0)
    R2 = R.transpose(1, 0, 2)
    cand_by_day = {}
    for d, c in zip(cd, cc):
        cand_by_day.setdefault(int(d), []).append(int(c))
    rng = np.random.default_rng(seed)
    Xs, Xst, Xc, Yr, Ys, W = [], [], [], [], [], []
    for t in range(19, e - 3):
        cnt = cs[t + 1] - cs[t - 19]
        wk = (cnt >= 20).all(-1)
        fin = np.isfinite(STAT[t]).all(-1) & np.isfinite(EX[1][t]) & np.isfinite(EX[2][t]) & np.isfinite(EX[3][t])
        ok = np.where(wk & fin)[0]
        if len(ok) < 60:
            continue
        n = min(codes_per_day, len(ok))
        pick = ok if n >= len(ok) else rng.choice(ok, n, replace=False)
        cl = np.asarray(sorted(set(pick.tolist()) | set(cand_by_day.get(t, []))), np.int64)
        Xs.append(R2[cl][:, t - 19:t + 1, :])
        Xst.append(STAT[t][cl])
        Xc.append(np.repeat(CTX[t][None, :], len(cl), 0))
        yr = np.zeros((len(cl), 3), np.float32); ys = np.zeros((len(cl), 3), np.float32)
        for k, h in enumerate((1, 2, 3)):
            yr[:, k] = _rank_targets(EX, t, ok, cl, k, h)
            ys[:, k] = (EX[h][t][cl] > 0).astype(np.float32)
        w = np.ones(len(cl), np.float32)
        clset = set(cand_by_day.get(t, ()))
        for j, c in enumerate(cl):
            if int(c) in clset:
                w[j] += 4.0
        if CTX[t, 0] > 0.5 and CTX[t, 4] > 0.55:
            w += 1.0
        Yr.append(yr); Ys.append(ys); W.append(w)
    Xs = np.concatenate(Xs); Xst = np.concatenate(Xst); Xc = np.concatenate(Xc)
    mu, sd = Xc.mean(0), Xc.std(0) + 1e-6
    return (Xs, (Xst * 2 - 1).astype(np.float32), ((Xc - mu) / sd).astype(np.float32),
            np.concatenate(Yr), np.concatenate(Ys), np.concatenate(W), (mu, sd))


def build_cand_train(panel, tr_end):
    """折内候选样本（微调集）：与测试候选完全同分布。"""
    days = panel["days"]; R = panel["R"]; EX = panel["EX"]; STAT = panel["STAT"]; CTX = panel["CTX"]
    cd = panel["cand_day"]; cc = panel["cand_code"]; nd, ncode, _ = R.shape
    e = np.searchsorted(days, tr_end)
    isf = np.isfinite(R).astype(np.float32)
    cs = np.concatenate([np.zeros((1, ncode, 8), np.float64), np.cumsum(isf, axis=0, dtype=np.float64)], 0)
    R2 = R.transpose(1, 0, 2)
    keep = np.where((cd <= e - 4) & np.isfinite(EX[1][cd, cc]) & np.isfinite(EX[2][cd, cc]) & np.isfinite(EX[3][cd, cc])
                    & (cs[cd + 1, cc] >= 20).all(-1))[0]
    d = cd[keep]; c = cc[keep]
    Xs = np.stack([R2[c[i]][d[i] - 19:d[i] + 1, :] for i in range(len(keep))]).astype(np.float32)
    Xst = (STAT[d, c] * 2 - 1).astype(np.float32)
    Xc = CTX[d]
    Yr = np.zeros((len(keep), 3), np.float32); Ys = np.zeros((len(keep), 3), np.float32)
    day_set = sorted(set(d.tolist()))
    for t in day_set:
        sel = np.where(d == t)[0]
        cnt = cs[t + 1] - cs[t - 19]
        ok = np.where((cnt >= 20).all(-1) & np.isfinite(EX[1][t]) & np.isfinite(EX[2][t]) & np.isfinite(EX[3][t]))[0]
        for k, h in enumerate((1, 2, 3)):
            Yr[sel, k] = _rank_targets(EX, t, ok, c[sel], k, h)
            Ys[sel, k] = (EX[h][t][c[sel]] > 0).astype(np.float32)
    return Xs, Xst, Xc, Yr, Ys, d


def train_stage(model, Xs, Xst, Xc, Yr, Ys, W, seed, epochs, lr, bs, val_frac=None, val_metric=False, cd=None):
    torch.manual_seed(seed)
    n = len(Xs)
    cut = int(n * (1 - val_frac)) if val_frac else n
    Xs_t = torch.tensor(Xs); Xst_t = torch.tensor(Xst); Xc_t = torch.tensor(Xc)
    Yr_t = torch.tensor(Yr); Ys_t = torch.tensor(Ys); W_t = torch.tensor(W)
    opt = torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=1e-4)
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=max(1, epochs))
    best, bad, best_state = -1e9, 0, None
    for ep in range(epochs):
        model.train()
        perm = np.random.default_rng(seed + ep).permutation(cut)
        tot = 0.0
        for i in range(0, cut, bs):
            ix = torch.tensor(perm[i:i + bs])
            opt.zero_grad()
            reg, logit = model(Xs_t[ix], Xst_t[ix], Xc_t[ix])
            loss = _loss(reg, logit, Yr_t[ix], Ys_t[ix], W_t[ix])
            loss.backward(); nn.utils.clip_grad_norm_(model.parameters(), 2.0); opt.step()
            tot += float(loss) * len(ix)
        sched.step()
        msg = f"ep{ep} loss={tot/cut:.4f}"
        if val_frac:
            model.eval()
            with torch.no_grad():
                reg, logit = model(Xs_t[cut:], Xst_t[cut:], Xc_t[cut:])
            vloss = float(_loss(reg, logit, Yr_t[cut:], Ys_t[cut:], W_t[cut:]))
            msg += f" val={vloss:.4f}"
            if val_metric and cd is not None:
                win = _top1_win(reg.numpy(), cd[cut:], Yr_t[cut:].numpy())
                msg += f" top1win={win:.3f}"
                score = win
            else:
                score = -vloss
            if score > best + 1e-6:
                best, bad = score, 0
                best_state = {k: z.clone() for k, z in model.state_dict().items()}
            else:
                bad += 1
                if bad >= 3:
                    print(f"[deep] {msg} (early stop)", flush=True)
                    break
        print(f"[deep] {msg}", flush=True)
    if best_state:
        model.load_state_dict(best_state)
    model.eval()
    return model


def _top1_win(reg, cd, yr):
    """折内候选日 top1（按 h=2/3 综合分）的「排序标签>0 比例」，仅用于折内早停。"""
    sc = reg[:, 1] + reg[:, 2]
    wins = 0; n = 0
    for t in np.unique(cd):
        sel = np.where(cd == t)[0]
        if len(sel) < 2:
            continue
        j = sel[np.argmax(sc[sel])]
        wins += int(yr[j, 1] + yr[j, 2] > 0); n += 1
    return wins / max(n, 1)


def predict(model, panel, mu_sd, rows_mask, bs=8192):
    days = panel["days"]; R = panel["R"]; STAT = panel["STAT"]; CTX = panel["CTX"]
    cd = panel["cand_day"]; cc = panel["cand_code"]
    idx = np.where(rows_mask)[0]
    R2 = R.transpose(1, 0, 2)
    Xs = np.stack([R2[cc[i]][cd[i] - 19:cd[i] + 1, :] for i in idx]).astype(np.float32)
    Xst = (STAT[cd[idx], cc[idx]] * 2 - 1).astype(np.float32)
    return idx, Xs, Xst, CTX[cd[idx]]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fold", default="all")
    ap.add_argument("--codes-per-day", type=int, default=200)
    ap.add_argument("--pre-epochs", type=int, default=8)
    ap.add_argument("--ft-epochs", type=int, default=10)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--tag", default="v2")
    args = ap.parse_args()
    panel = pickle.loads(PANEL.read_bytes())
    days = panel["days"]; cd = panel["cand_day"]
    preds = pickle.loads(PREDS.read_bytes()) if PREDS.exists() else {}
    folds = [f for f in FOLDS if args.fold == "all" or f[0] == args.fold]
    for name, tr_end, ts, te in folds:
        t0 = time.time()
        Xb = build_broad(panel, tr_end, args.codes_per_day, args.seed)
        mu_sd = Xb[6]
        print(f"[deep] broad {Xb[0].shape} {time.time()-t0:.0f}s", flush=True)
        model = Net()
        model = train_stage(model, Xb[0], Xb[1], ((Xb[2])), Xb[3], Xb[4], Xb[5],
                            seed=args.seed, epochs=args.pre_epochs, lr=1.5e-3, bs=512)
        Xc = build_cand_train(panel, tr_end)
        print(f"[deep] ft cand {Xc[0].shape} {time.time()-t0:.0f}s", flush=True)
        Xst = (Xc[1]).astype(np.float32)
        Xctx = ((Xc[2] - mu_sd[0]) / mu_sd[1]).astype(np.float32)
        model = train_stage(model, Xc[0], Xst, Xctx, Xc[3], Xc[4], np.ones(len(Xc[0]), np.float32),
                            seed=args.seed, epochs=args.ft_epochs, lr=3e-4, bs=256,
                            val_frac=0.3, val_metric=True, cd=Xc[5])
        i_ts = int(np.searchsorted(days, ts)); i_te = int(np.searchsorted(days, te, side="right")) - 1
        m = (cd >= i_ts) & (cd <= i_te)
        idx, Xs2, Xst2, Xctx2 = predict(model, panel, mu_sd, m)
        regs, probs = [], []
        with torch.no_grad():
            for i in range(0, len(idx), 8192):
                j = slice(i, i + 8192)
                reg, logit = model(torch.tensor(Xs2[j]), torch.tensor(Xst2[j]), torch.tensor(Xctx2[j]))
                regs.append(reg.numpy()); probs.append(torch.sigmoid(logit).numpy())
        preds[name] = {"idx": idx, "reg": np.concatenate(regs), "prob": np.concatenate(probs),
                       "tr_end": tr_end, "ts": ts, "te": te, "seed": args.seed, "tag": args.tag,
                       "n_train": int(len(Xb[0])), "n_ft": int(len(Xc[0])),
                       "elapsed_s": round(time.time() - t0, 1)}
        PREDS.write_bytes(pickle.dumps(preds, protocol=4))
        print(f"[deep] fold {name} done n_cand={len(idx)} {time.time()-t0:.0f}s", flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
