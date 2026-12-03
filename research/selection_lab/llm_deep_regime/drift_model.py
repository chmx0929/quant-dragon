#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""深度时序模型的「分布漂移」变体（严格 PIT）。

对照组 = llm_deep/deep_model.py 的两段训练（全市场预训练 + 候选微调）。
本文件只加**训练方案**层面的变化，架构不变（直接 import 其 Net/_loss 组件，保证同构）：

  v3_base      严格 PIT 复现（对照）
  v3_cls       win-rate 导向：分类头（P(超额>0)）损失权重 0.4 → 1.5
  v3_regbal    regime 平衡：预训练/微调样本按 4 个 regime 桶等质量加权
  v3_rec250    近端加权：样本权重 exp(-ln2·age/250 交易日)
  v3_roll12    滚动窗口：微调集只用最近 12 个月候选（预训练不变）
  v3_combo     regbal + 温和近端加权(hl=500) + cls_w=1.0
  v3_listwise  当日候选池 listwise top-1 损失（直接优化 Top1 胜负）
  v3_nofinetune 只做全市场预训练（候选×5 加权），不做候选微调（抗过拟合）

PIT 约束（全部用严格口径，T 日标签必须 T+1+h <= 折末）：
  - 预训练 t 循环上界 e-3；微调 / 标签 CD 上界 e-1-h；
  - 早停只用折内最后 30% 候选日（全部落在训练折内）；
  - 测试折分数只做前向推理。
"""
from __future__ import annotations

import argparse
import os
import pickle
from pathlib import Path
import sys
import time

sys.dont_write_bytecode = True

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

import regime_lib as L

torch.set_num_threads(int(os.environ.get("DRIFT_THREADS", "6")))

from deep_model import Net, _rank_targets, _top1_win  # noqa: E402  架构同构，只读复用

PREDS_OUT = L.OUTDIR / "regime_preds.pkl"

VARIANTS = {
    "v3_base":       dict(cls_w=0.4, regbal=0.0, rec_hl=None, ft=True, listwise=0.0, ft_months=None),
    "v3_cls":        dict(cls_w=1.5, regbal=0.0, rec_hl=None, ft=True, listwise=0.0, ft_months=None),
    "v3_regbal":     dict(cls_w=0.4, regbal=1.0, rec_hl=None, ft=True, listwise=0.0, ft_months=None),
    "v3_rec250":     dict(cls_w=0.4, regbal=0.0, rec_hl=250.0, ft=True, listwise=0.0, ft_months=None),
    "v3_roll12":     dict(cls_w=0.4, regbal=0.0, rec_hl=None, ft=True, listwise=0.0, ft_months=12),
    "v3_combo":      dict(cls_w=1.0, regbal=1.0, rec_hl=500.0, ft=True, listwise=0.0, ft_months=None),
    "v3_listwise":   dict(cls_w=1.0, regbal=0.0, rec_hl=None, ft=True, listwise=1.0, ft_months=None),
    "v3_nofinetune": dict(cls_w=0.4, regbal=0.0, rec_hl=None, ft=False, listwise=0.0, ft_months=None),
}


def _loss3(reg, logit, yr, ys, w, cls_w=0.4):
    tot = 0.0
    ws = w.sum().clamp_min(1e-9)
    for k in range(3):
        tot = tot + ((w * (reg[:, k] - yr[:, k]) ** 2).sum() / ws
                     + cls_w * (w * F.binary_cross_entropy_with_logits(logit[:, k], ys[:, k],
                                                                      reduction="none")).sum() / ws)
    return tot / 3.0


def day_listwise(score, dayc, tgt):
    """当日候选池 softmax 交叉熵（listwise top-1）：tgt 为当日归一化的正收益指示。"""
    u, inv = torch.unique(dayc, return_inverse=True)
    mx = torch.full((len(u),), -1e9).index_reduce_(0, inv, score.detach(), "amax", include_self=False)
    z = torch.exp(score - mx[inv])
    denom = torch.zeros(len(u)).index_add_(0, inv, z)
    logp = (score - mx[inv]) - torch.log(denom[inv].clamp_min(1e-9))
    return -(tgt * logp).sum() / max(len(u), 1)


def build_broad(panel, tr_end, codes_per_day=200, seed=7, rec_hl=None, regbal=0.0):
    """全市场预训练集（PIT）：每抽 200 只 + 当日候选，权重候选×5。"""
    days = panel["days"]; R = panel["R"]; EX = panel["EX"]; STAT = panel["STAT"]; CTX = panel["CTX"]
    cd = panel["cand_day"]; cc = panel["cand_code"]
    nd, ncode, _ = R.shape
    e = int(np.searchsorted(days, tr_end))
    isf = np.isfinite(R).astype(np.float32)
    cs = np.concatenate([np.zeros((1, ncode, 8), np.float64), np.cumsum(isf, axis=0, dtype=np.float64)], 0)
    R2 = R.transpose(1, 0, 2)
    cand_by_day = {}
    for d, c in zip(cd, cc):
        cand_by_day.setdefault(int(d), []).append(int(c))
    rng = np.random.default_rng(seed)
    Xs, Xst, Xc, Yr, Ys, W, Tl = [], [], [], [], [], [], []
    for t in range(19, e - 3):
        cnt = cs[t + 1] - cs[t - 19]
        wk = (cnt >= 20).all(-1)
        fin = (np.isfinite(STAT[t]).all(-1) & np.isfinite(EX[1][t]) & np.isfinite(EX[2][t])
               & np.isfinite(EX[3][t]))
        ok = np.where(wk & fin)[0]
        if len(ok) < 60:
            continue
        n = min(codes_per_day, len(ok))
        pick = ok if n >= len(ok) else rng.choice(ok, n, replace=False)
        cl = np.asarray(sorted(set(pick.tolist()) | set(cand_by_day.get(t, []))), np.int64)
        Xs.append(R2[cl][:, t - 19:t + 1, :])
        Xst.append(STAT[t][cl])
        Xc.append(np.repeat(CTX[t][None, :], len(cl), 0))
        yr = np.zeros((len(cl), 3), np.float32)
        ys = np.zeros((len(cl), 3), np.float32)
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
        Tl.append(np.full(len(cl), t, np.int32))
    Xs = np.concatenate(Xs); Xst = np.concatenate(Xst); Xc = np.concatenate(Xc)
    Yr = np.concatenate(Yr); Ys = np.concatenate(Ys); W = np.concatenate(W); T = np.concatenate(Tl)
    mu, sd = Xc.mean(0), Xc.std(0) + 1e-6
    Xc_n = ((Xc - mu) / sd).astype(np.float32)
    # ---- 样本权重：近端加权 + regime 等质量 ----
    W = W.astype(np.float64)
    if rec_hl:
        age = np.maximum(e - T, 0).astype(np.float64)
        W = W * np.exp(-np.log(2.0) * age / float(rec_hl))
    if regbal:
        reg = regime_series_index(panel)
        rb = reg["regime4"][T]
        cnt = np.bincount(rb, minlength=4).astype(np.float64)
        mult = np.where(cnt[rb] > 0, rb.size / (4.0 * cnt[rb]), 0.0)
        W = W * (1.0 + regbal * (mult - 1.0))
    W = W / max(W.mean(), 1e-9)
    return (Xs.astype(np.float32), (Xst * 2 - 1).astype(np.float32), Xc_n, Yr, Ys,
            W.astype(np.float32), (mu, sd), T)


_REG_CACHE = {}


def regime_series_index(panel):
    key = id(panel)
    if key not in _REG_CACHE:
        _REG_CACHE[key] = L.regime_series(panel)
    return _REG_CACHE[key]


def build_cand_train(panel, tr_end, ft_months=None, rec_hl=None, regbal=0.0):
    """折内候选微调集（严格 PIT：T+1+h <= 折末）。"""
    days = panel["days"]; R = panel["R"]; EX = panel["EX"]; STAT = panel["STAT"]; CTX = panel["CTX"]
    cd = panel["cand_day"]; cc = panel["cand_code"]
    nd, ncode, _ = R.shape
    e = int(np.searchsorted(days, tr_end))
    isf = np.isfinite(R).astype(np.float32)
    cs = np.concatenate([np.zeros((1, ncode, 8), np.float64), np.cumsum(isf, axis=0, dtype=np.float64)], 0)
    R2 = R.transpose(1, 0, 2)
    ok_rows = ((cd + 1 + 3 <= e) & np.isfinite(EX[1][cd, cc]) & np.isfinite(EX[2][cd, cc])
               & np.isfinite(EX[3][cd, cc]) & (cs[cd + 1, cc] >= 20).all(-1))
    if ft_months:
        ok_rows = ok_rows & (cd >= e - int(ft_months * 21))
    keep = np.where(ok_rows)[0]
    d = cd[keep]; c = cc[keep]
    Xs = np.stack([R2[c[i]][d[i] - 19:d[i] + 1, :] for i in range(len(keep))]).astype(np.float32)
    Xst = (STAT[d, c] * 2 - 1).astype(np.float32)
    Xc = CTX[d]
    Yr = np.zeros((len(keep), 3), np.float32)
    Ys = np.zeros((len(keep), 3), np.float32)
    for t in sorted(set(d.tolist())):
        sel = np.where(d == t)[0]
        cnt = cs[t + 1] - cs[t - 19]
        okd = np.where((cnt >= 20).all(-1) & np.isfinite(EX[1][t]) & np.isfinite(EX[2][t])
                       & np.isfinite(EX[3][t]))[0]
        for k, h in enumerate((1, 2, 3)):
            Yr[sel, k] = _rank_targets(EX, t, okd, c[sel], k, h)
            Ys[sel, k] = (EX[h][t][c[sel]] > 0).astype(np.float32)
    W = np.ones(len(keep), np.float64)
    if rec_hl:
        age = np.maximum(e - d, 0).astype(np.float64)
        W = W * np.exp(-np.log(2.0) * age / float(rec_hl))
    if regbal:
        r4 = regime_series_index(panel)["regime4"][d]
        cnt = np.bincount(r4, minlength=4).astype(np.float64)
        mult = np.where(cnt[r4] > 0, r4.size / (4.0 * cnt[r4]), 0.0)
        W = W * (1.0 + regbal * (mult - 1.0))
    W = (W / max(W.mean(), 1e-9)).astype(np.float32)
    # listwise 软目标：当日正收益候选的归一化权重（只用 h2 标签 = 主目标持有期）
    tgt = (EX[2][d, c] > 0).astype(np.float32)
    denom = np.maximum(np.bincount(d, weights=tgt, minlength=nd)[d], 1.0)
    tgt = tgt / denom
    return Xs, Xst, Xc, Yr, Ys, d, W, tgt


def train_stage(model, Xs, Xst, Xc, Yr, Ys, W, seed, epochs, lr, bs, cls_w=0.4,
                val_frac=None, val_metric=False, cd=None, dayc=None, tgt=None, listwise=0.0):
    torch.manual_seed(seed)
    n = len(Xs)
    cut = int(n * (1 - val_frac)) if val_frac else n
    Xs_t = torch.tensor(Xs); Xst_t = torch.tensor(Xst); Xc_t = torch.tensor(Xc)
    Yr_t = torch.tensor(Yr); Ys_t = torch.tensor(Ys); W_t = torch.tensor(W)
    dayc_t = torch.tensor(dayc, dtype=torch.int64) if dayc is not None else None
    tgt_t = torch.tensor(tgt) if tgt is not None else None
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
            loss = _loss3(reg, logit, Yr_t[ix], Ys_t[ix], W_t[ix], cls_w)
            if listwise > 0 and dayc_t is not None:
                sc = 0.5 * reg[:, 1] + torch.sigmoid(logit[:, 1])
                loss = loss + listwise * day_listwise(sc, dayc_t[ix], tgt_t[ix])
            loss.backward()
            nn.utils.clip_grad_norm_(model.parameters(), 2.0)
            opt.step()
            tot += float(loss) * len(ix)
        sched.step()
        msg = f"ep{ep} loss={tot/cut:.4f}"
        if val_frac:
            model.eval()
            with torch.no_grad():
                reg, logit = model(Xs_t[cut:], Xst_t[cut:], Xc_t[cut:])
            vloss = float(_loss3(reg, logit, Yr_t[cut:], Ys_t[cut:], W_t[cut:], cls_w))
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
                    print(f"[drift] {msg} (early stop)", flush=True)
                    break
        print(f"[drift] {msg}", flush=True)
    if best_state:
        model.load_state_dict(best_state)
    model.eval()
    return model


def run_fold(panel, name, tr_end, ts, te, cfg, seed, codes_per_day=200,
             pre_epochs=8, ft_epochs=10):
    t0 = time.time()
    Xb = build_broad(panel, tr_end, codes_per_day, seed, rec_hl=cfg["rec_hl"], regbal=cfg["regbal"])
    mu_sd = Xb[6]
    print(f"[drift] broad {Xb[0].shape} {time.time()-t0:.0f}s", flush=True)
    model = Net()
    model = train_stage(model, Xb[0], Xb[1], Xb[2], Xb[3], Xb[4], Xb[5],
                        seed=seed, epochs=pre_epochs, lr=1.5e-3, bs=512, cls_w=cfg["cls_w"])
    n_ft = 0
    if cfg["ft"]:
        Xc = build_cand_train(panel, tr_end, ft_months=cfg["ft_months"],
                              rec_hl=cfg["rec_hl"], regbal=cfg["regbal"])
        n_ft = len(Xc[0])
        print(f"[drift] ft cand {Xc[0].shape} {time.time()-t0:.0f}s", flush=True)
        Xctx = ((Xc[2] - mu_sd[0]) / mu_sd[1]).astype(np.float32)
        model = train_stage(model, Xc[0], Xc[1], Xctx, Xc[3], Xc[4], Xc[6],
                            seed=seed, epochs=ft_epochs, lr=3e-4, bs=256, cls_w=cfg["cls_w"],
                            val_frac=0.3, val_metric=True, cd=Xc[5],
                            dayc=Xc[5], tgt=Xc[7], listwise=cfg["listwise"])
    days = panel["days"]
    cd_ = panel["cand_day"]
    i_ts = int(np.searchsorted(days, ts))
    i_te = int(np.searchsorted(days, te, side="right")) - 1
    m = (cd_ >= i_ts) & (cd_ <= i_te)
    idx, Xs2, Xst2, Xctx2 = predict(model, panel, m)
    regs, probs = [], []
    with torch.no_grad():
        for i in range(0, len(idx), 8192):
            j = slice(i, i + 8192)
            reg, logit = model(torch.tensor(Xs2[j]), torch.tensor(Xst2[j]), torch.tensor(Xctx2[j]))
            regs.append(reg.numpy()); probs.append(torch.sigmoid(logit).numpy())
    return {"idx": idx, "reg": np.concatenate(regs), "prob": np.concatenate(probs),
            "tr_end": tr_end, "ts": ts, "te": te, "seed": seed, "n_ft": int(n_ft),
            "n_train": int(len(Xb[0])), "elapsed_s": round(time.time() - t0, 1),
            "cfg": {k: (v if not isinstance(v, float) else v) for k, v in cfg.items()}}


def predict(model, panel, rows_mask, bs=8192):
    cd = panel["cand_day"]; cc = panel["cand_code"]
    R = panel["R"]; STAT = panel["STAT"]; CTX = panel["CTX"]
    idx = np.where(rows_mask)[0]
    R2 = R.transpose(1, 0, 2)
    Xs = np.stack([R2[cc[i]][cd[i] - 19:cd[i] + 1, :] for i in idx]).astype(np.float32)
    Xst = (STAT[cd[idx], cc[idx]] * 2 - 1).astype(np.float32)
    return idx, Xs, Xst, CTX[cd[idx]]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--variants", default="all")
    ap.add_argument("--folds", default="all")
    ap.add_argument("--seeds", default="7")
    ap.add_argument("--codes-per-day", type=int, default=200)
    ap.add_argument("--pre-epochs", type=int, default=8)
    ap.add_argument("--ft-epochs", type=int, default=10)
    ap.add_argument("--out", default=str(PREDS_OUT))
    args = ap.parse_args()
    panel = L.load_panel()
    variants = list(VARIANTS) if args.variants == "all" else args.variants.split(",")
    folds = [f for f in L.FOLDS if args.folds == "all" or f[0] in args.folds.split(",")]
    seeds = [int(s) for s in args.seeds.split(",")]
    out_path = Path(args.out) if "Path" in globals() else __import__("pathlib").Path(args.out)
    preds = pickle.loads(out_path.read_bytes()) if out_path.exists() else {}
    for v in variants:
        for seed in seeds:
            for name, tr_end, ts, te in folds:
                key = f"{v}__s{seed}__{name}"
                if key in preds:
                    print(f"[drift] skip {key}", flush=True)
                    continue
                print(f"[drift] === {key} ===", flush=True)
                try:
                    preds[key] = run_fold(panel, name, tr_end, ts, te, VARIANTS[v], seed,
                                          args.codes_per_day, args.pre_epochs, args.ft_epochs)
                    preds[key]["variant"] = v
                    preds[key]["fold"] = name
                    out_path.write_bytes(pickle.dumps(preds, protocol=4))
                    print(f"[drift] {key} done n={len(preds[key]['idx'])} "
                          f"{preds[key]['elapsed_s']}s", flush=True)
                except Exception as ex:  # noqa: BLE001
                    print(f"[drift] FAIL {key}: {type(ex).__name__}: {ex}", flush=True)
                    raise
    print(f"[drift] all done, {len(preds)} entries -> {out_path}", flush=True)


if __name__ == "__main__":
    main()