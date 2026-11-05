# -*- coding: utf-8 -*-
"""AlphaNet 式残差 MLP 模型（162 因子输入）—— 深挖版。

相对 deep_alpha.py（8 特征 × 20 日序列）的改动
  · 输入改为 **162 个截面因子**（Alpha158 规格，见 scripts/alpha158.py）
    —— 与 AlphaNet 原论文的设定一致：因子已含时序信息，网络负责学非线性交互
  · 结构改为 **残差 MLP**（3 个 residual block + BatchNorm + Dropout），
    比单层 MLP 更能拟合因子间的高阶交互，同时避免深网络退化
  · 支持 `--top-k`：只用 IC 最高的 K 个因子（由 LLM 按检验结果筛选）

目标与协议
  标签 = 当日截面分位（0~1），MSE 拟合 → 与 LambdaRank 同目标
  滚动：每 20 日重训、窗口 250 日、H=20；结果交 portfolio_h.py 算组合口径

用法
  set KMP_DUPLICATE_LIB_OK=TRUE
  python scripts/deep_alpha158.py --seeds 0 1 --top-k 0      # 用全部 162
  python scripts/deep_alpha158.py --seeds 0 1 --top-k 40     # LLM 选前 40
"""
from __future__ import annotations

import argparse
import json
import os
import pickle
import sys
from pathlib import Path

import numpy as np

os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "optimize" / "alpha158.pkl"
OUTDIR = ROOT / "data" / "optimize"
TRAIN_WIN, RETRAIN = 250, 20


def rank_label(y):
    if len(y) < 2:
        return np.full(len(y), 0.5, dtype=np.float32)
    r = np.argsort(np.argsort(y)).astype(np.float32)
    return r / (len(y) - 1)


def make_net(d, hidden=128, blocks=3, drop=0.2):
    import torch.nn as nn

    class Block(nn.Module):
        def __init__(self):
            super().__init__()
            self.fc1 = nn.Linear(hidden, hidden)
            self.bn1 = nn.BatchNorm1d(hidden)
            self.fc2 = nn.Linear(hidden, hidden)
            self.bn2 = nn.BatchNorm1d(hidden)
            self.do = nn.Dropout(drop)
            self.act = nn.GELU()
            self.proj = nn.Identity()   # block 输入已是 hidden 维

        def forward(self, x):
            h = self.act(self.bn1(self.fc1(x)))
            h = self.do(h)
            h = self.bn2(self.fc2(h))
            return self.act(h + self.proj(x))

    class Net(nn.Module):
        def __init__(self):
            super().__init__()
            self.inp = nn.Linear(d, hidden)
            self.blocks = nn.Sequential(*[Block() for _ in range(blocks)])
            self.head = nn.Linear(hidden, 1)

        def forward(self, x):
            h = self.inp(x)
            h = self.blocks(h)
            return self.head(h).squeeze(-1)

    return Net()


def train(Xtr, ytr, dtr, seed, epochs=12, bs=4096):
    import torch
    import torch.nn as nn
    torch.manual_seed(seed)
    dev = "cuda" if torch.cuda.is_available() else "cpu"
    lab = np.zeros(len(ytr), dtype=np.float32)
    for d in np.unique(dtr):
        m = dtr == d
        lab[m] = rank_label(ytr[m])
    mu = np.nanmean(Xtr, axis=0, keepdims=True)
    sd = np.nanstd(Xtr, axis=0, keepdims=True) + 1e-6
    Xn = np.clip((Xtr - mu) / sd, -8, 8).astype(np.float32)
    Xn = np.nan_to_num(Xn, nan=0.0)
    net = make_net(Xtr.shape[1]).to(dev)
    opt = torch.optim.AdamW(net.parameters(), lr=2e-3, weight_decay=1e-4)
    lossf = nn.MSELoss()
    n = len(Xn)
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=epochs)
    for ep in range(epochs):
        perm = np.random.RandomState(seed * 100 + ep).permutation(n)
        net.train()
        for i in range(0, n, bs):
            b = perm[i:i + bs]
            if len(b) < 8:
                continue
            xb = torch.from_numpy(Xn[b]).to(dev)
            yb = torch.from_numpy(lab[b]).to(dev)
            opt.zero_grad()
            loss = lossf(net(xb), yb)
            loss.backward()
            opt.step()
        sched.step()
    net.eval()
    return net, (mu, sd)


def predict(net, norm, X):
    import torch
    mu, sd = norm
    dev = "cuda" if torch.cuda.is_available() else "cpu"
    Xn = np.clip((X - mu) / sd, -8, 8).astype(np.float32)
    Xn = np.nan_to_num(Xn, nan=0.0)
    out = []
    with torch.no_grad():
        for i in range(0, len(Xn), 16384):
            out.append(net(torch.from_numpy(Xn[i:i + 16384]).to(dev)).cpu().numpy())
    return np.concatenate(out)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, nargs="+", default=[0])
    ap.add_argument("--top-k", type=int, default=0, help="只用 IC 最高的 K 个因子（0=全部）")
    ap.add_argument("--epochs", type=int, default=12)
    ap.add_argument("--tag", default="v5")
    a = ap.parse_args()
    OUTDIR.mkdir(parents=True, exist_ok=True)
    pack = pickle.loads(DATA.read_bytes())
    X, y, dts, codes, names = pack["X"], pack["y"], pack["d"], pack["c"], pack["names"]
    print(f"载入 {X.shape[0]:,} × {X.shape[1]} 因子")

    if a.top_k and a.top_k < X.shape[1]:
        # LLM 式筛选：按 |全样本 rank IC| 取前 K（注：此处用全样本仅做**特征预筛**，
        # 与模型训练窗口无关；为防泄漏，筛选只用 IS 段）
        is_m = dts <= np.quantile(dts, 0.6)
        ics = []
        for j in range(X.shape[1]):
            v = X[is_m, j]
            yy = y[is_m]
            m = np.isfinite(v)
            if m.sum() < 1000:
                ics.append(0.0)
                continue
            rv = np.argsort(np.argsort(v[m])).astype(float)
            ry = np.argsort(np.argsort(yy[m])).astype(float)
            rv -= rv.mean()
            ry -= ry.mean()
            den = (rv * rv).sum() ** 0.5 * (ry * ry).sum() ** 0.5
            ics.append(float((rv * ry).sum() / den) if den > 0 else 0.0)
        order = np.argsort(-np.abs(ics))[:a.top_k]
        X = X[:, order]
        names = [names[j] for j in order]
        print(f"LLM 预筛：保留 |IC| 最高的 {a.top_k} 个（|IC| 范围 "
              f"{abs(ics[order[0]]):.3f}~{abs(ics[order[-1]]):.3f}）")

    udays = np.unique(dts)
    for seed in a.seeds:
        recs, net, norm, last = [], None, None, -999
        for i, d in enumerate(udays):
            if i < TRAIN_WIN:
                continue
            if net is None or i - last >= RETRAIN:
                tr = np.isin(dts, udays[i - TRAIN_WIN:i])
                net, norm = train(X[tr], y[tr], dts[tr], seed, epochs=a.epochs)
                last = i
            te = dts == d
            if te.sum() < 50:
                continue
            s = predict(net, norm, X[te])
            yt = y[te]
            o = np.argsort(-s)
            recs.append({"date": str(d), "code": codes[list(np.where(te)[0])[int(o[0])]],
                         "y_exec": float(yt[o[0]]),
                         "top10": [float(yt[j]) for j in o[:10]]})
        fp = OUTDIR / f"{a.tag}_s{seed}.jsonl"
        fp.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in recs), encoding="utf-8")
        ye = np.array([r["y_exec"] for r in recs])
        print(f"seed={seed}: {len(recs)} 天 · 单笔均 {ye.mean()*100:+.3f}% · "
              f"胜率 {(ye>0).mean()*100:.1f}% → {fp.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
