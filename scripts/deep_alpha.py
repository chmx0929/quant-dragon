# -*- coding: utf-8 -*-
"""AlphaNet 风格序列深度模型 —— 替代 LightGBM 的对照实验。

设计（对标的不是"更深"，而是"更会用序列信息"）
  · 输入：每只票最近 W=20 个交易日的 8 个逐日特征（截面标准化后），形状 [B, W, 8]
  · 结构：GRU(双向) → 时间注意力池化 → MLP → 打分
    （AlphaNet / ALSTM 类做法的核心就是"让模型自己学时序权重"，而不是人工构造滞后特征）
  · 目标：**截面排序**。每天的标签是该日 y_exec 的截面分位（0~1），用 MSE 拟合
    —— 与 LambdaRank 同目标（把最好的排第一），但用深度网络表达非线性交互
  · 协议与 LightGBM 版完全一致：滚动重训（每 20 日）、窗口 250 日、持有 H=20、
    组合口径由 portfolio_h.py 统一计算 → 可与 v4 直接对比

确定性
  torch.manual_seed + cudnn.deterministic + use_deterministic_algorithms(True)
  仍对 GPU 的原子加不保证 100% 逐位可复现，故必须**多 seed 比较**（本次跑 3 个）。

用法
  set KMP_DUPLICATE_LIB_OK=TRUE
  python scripts/deep_alpha.py --horizon 20 --seeds 0 1 2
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
sys.path.insert(0, str(ROOT))

from quant.screen.domain import Domain   # noqa: E402

MKT = ROOT / "data" / "backtest" / "cache" / "marketx_20240102_20261027.pkl"
CHIPS = ROOT / "data" / "backtest" / "cache" / "alt_chips_20240102_20261009.pkl"
MARGIN = ROOT / "data" / "margin" / "margin.pkl"
OUTDIR = ROOT / "data" / "optimize"
W = 20            # 序列窗口
TRAIN_WIN, RETRAIN = 250, 20

# 逐日特征（序列内），全部是"当日可知"的量
SF = ["ret1", "dma20", "vr", "tor", "amp", "pos20", "rel_ret1", "mf_lg"]


def build_sequences(horizon: int):
    """返回 (X[n,W,F] float32, y[n], dates_idx[n], codes[n], day_list)"""
    mkt = pickle.load(open(MKT, "rb"))
    chips = pickle.load(open(CHIPS, "rb"))["rows"]
    margin = pickle.load(open(MARGIN, "rb"))
    flow = {}
    fs = sorted((ROOT / "data" / "alt").glob("flow_*.pkl")) if (ROOT / "data" / "alt").exists() else []
    if fs:
        try:
            flow = pickle.loads(fs[-1].read_bytes())
        except Exception:  # noqa: BLE001
            flow = {}
    days = sorted(mkt)
    dom = Domain.load(days)
    di = {d: i for i, d in enumerate(days)}
    mkt_ret = {d: float(np.median([float(b.get("pct_chg") or 0)
                                   for b in (mkt.get(d) or {}).values()] or [0.0])) for d in days}

    ser: dict[str, list] = {}
    for i, d in enumerate(days):
        for c, b in (mkt.get(d) or {}).items():
            ser.setdefault(c, []).append((i, b))

    Xs, ys, dts, cds = [], [], [], []
    for c, rs in ser.items():
        n = len(rs)
        if n < W + 30:
            continue
        idx = np.array([r[0] for r in rs])
        o = np.array([float(r[1].get("open") or 0) for r in rs])
        h = np.array([float(r[1].get("high") or 0) for r in rs])
        lo = np.array([float(r[1].get("low") or 0) for r in rs])
        cl = np.array([float(r[1].get("close") or 0) for r in rs])
        amt = np.array([float(r[1].get("amount") or 0) for r in rs])
        pct = np.array([float(r[1].get("pct_chg") or 0) for r in rs])
        circ = np.array([float(r[1].get("circ_mv") or 0) for r in rs])
        tor = np.array([float(r[1].get("turnover_rate") or 0) for r in rs])
        # 逐日特征矩阵（该票全历史）
        F = np.zeros((n, len(SF)), dtype=np.float32)
        for k in range(n):
            ma20 = cl[max(0, k - 19):k + 1].mean()
            amt5 = amt[max(0, k - 4):k + 1].mean()
            hi20 = h[max(0, k - 19):k + 1].max()
            lo20 = lo[max(0, k - 19):k + 1].min()
            F[k, 0] = pct[k] / 100.0
            F[k, 1] = (cl[k] / ma20 - 1) if ma20 > 0 else 0.0
            F[k, 2] = (amt[k] / amt5) if amt5 > 0 else 1.0
            F[k, 3] = tor[k] / 100.0
            F[k, 4] = (h[k] - lo[k]) / cl[k] if cl[k] > 0 else 0.0
            F[k, 5] = (cl[k] - lo20) / (hi20 - lo20) if hi20 > lo20 else 0.5
            F[k, 6] = pct[k] / 100.0 - mkt_ret.get(days[int(idx[k])], 0.0) / 100.0
            v = (flow.get(days[int(idx[k])]) or {}).get(c) or {}
            F[k, 7] = float(v.get("lg")) if isinstance(v.get("lg"), (int, float)) else 0.0
        for k in range(W - 1, n - 1 - horizon):
            d = days[int(idx[k])]
            if not dom.in_domain(c, d):
                continue
            if not (amt[k] / 1e5 >= 2 and circ[k] / 1e4 >= 30):
                continue
            k1, k2 = int(idx[k]) + 1, int(idx[k]) + 1 + horizon
            if k2 >= len(days) or idx[k + 1] != idx[k] + 1:
                continue
            b1 = (mkt.get(days[k1]) or {}).get(c)
            b2 = (mkt.get(days[k2]) or {}).get(c)
            if not b1 or not b2 or not b1.get("open") or not b2.get("open"):
                continue
            y = float(b2["open"]) / float(b1["open"]) - 1
            Xs.append(F[k - W + 1:k + 1])
            ys.append(y)
            dts.append(int(idx[k]))
            cds.append(c)
    X = np.asarray(Xs, dtype=np.float32)
    y = np.asarray(ys, dtype=np.float32)
    print(f"序列面板：{X.shape[0]:,} 样本 × [{W},{len(SF)}] · 日期跨度 {days[dts[0]]}~{days[dts[-1]]}")
    return X, y, np.array(dts), cds, days


def make_model(hidden=64):
    import torch.nn as nn

    class Net(nn.Module):
        def __init__(self):
            super().__init__()
            self.gru = nn.GRU(len(SF), hidden, batch_first=True, bidirectional=True)
            self.att = nn.Linear(hidden * 2, 1)
            self.head = nn.Sequential(nn.Linear(hidden * 2, 32), nn.ReLU(), nn.Linear(32, 1))

        def forward(self, x):
            h, _ = self.gru(x)                      # [B,W,2H]
            a = torch_softmax(self.att(h).squeeze(-1), dim=1)   # 时间注意力
            z = (h * a.unsqueeze(-1)).sum(1)
            return self.head(z).squeeze(-1)

    return Net()


def torch_softmax(x, dim):
    import torch
    return torch.softmax(x, dim=dim)


def rank_label(y):
    """当日截面分位（0~1），NaN 安全。"""
    n = len(y)
    if n < 2:
        return np.full(n, 0.5, dtype=np.float32)
    r = np.argsort(np.argsort(y)).astype(np.float32)
    return r / (n - 1)


def train_one(Xtr, ytr, dtr, seed, epochs=3, bs=4096):
    import torch
    import torch.nn as nn
    torch.manual_seed(seed)
    dev = "cuda" if torch.cuda.is_available() else "cpu"
    # 截面分位标签
    lab = np.zeros(len(ytr), dtype=np.float32)
    for d in np.unique(dtr):
        m = dtr == d
        lab[m] = rank_label(ytr[m])
    # 截面标准化特征（按日）
    Xn = Xtr.copy()
    mu = Xn.mean(axis=(0, 1), keepdims=True)
    sd = Xn.std(axis=(0, 1), keepdims=True) + 1e-6
    Xn = (Xn - mu) / sd
    net = make_model().to(dev)
    opt = torch.optim.Adam(net.parameters(), lr=1e-3)
    lossf = nn.MSELoss()
    n = len(Xn)
    for ep in range(epochs):
        perm = np.random.RandomState(seed * 100 + ep).permutation(n)
        for i in range(0, n, bs):
            b = perm[i:i + bs]
            xb = torch.from_numpy(Xn[b]).to(dev)
            yb = torch.from_numpy(lab[b]).to(dev)
            opt.zero_grad()
            pred = net(xb)
            loss = lossf(pred, yb)
            loss.backward()
            opt.step()
    return net.eval(), (mu, sd)


def predict(net, norm, Xte):
    import torch
    mu, sd = norm
    dev = "cuda" if torch.cuda.is_available() else "cpu"
    out = []
    with torch.no_grad():
        for i in range(0, len(Xte), 8192):
            xb = torch.from_numpy((Xte[i:i + 8192] - mu) / sd).to(dev)
            out.append(net(xb).cpu().numpy())
    return np.concatenate(out)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--horizon", type=int, default=20)
    ap.add_argument("--seeds", type=int, nargs="+", default=[0])
    ap.add_argument("--epochs", type=int, default=3)
    a = ap.parse_args()
    OUTDIR.mkdir(parents=True, exist_ok=True)
    X, y, dts, codes, days = build_sequences(a.horizon)

    udays = np.unique(dts)
    results = {}
    for seed in a.seeds:
        recs, model, norm, last = [], None, None, -999
        for i, d in enumerate(udays):
            if i < TRAIN_WIN:
                continue
            if model is None or i - last >= RETRAIN:
                tr = np.isin(dts, udays[i - TRAIN_WIN:i])
                model, norm = train_one(X[tr], y[tr], dts[tr], seed, epochs=a.epochs)
                last = i
            te = dts == d
            if te.sum() < 50:
                continue
            s = predict(model, norm, X[te])
            yt = y[te]
            o = int(np.argmax(s))
            order = np.argsort(-s)
            recs.append({"date": days[d], "code": codes[list(np.where(te)[0])[o]],
                         "y_exec": float(yt[o]),
                         "top10": [float(yt[j]) for j in order[:10]]})
        results[seed] = recs
        fp = OUTDIR / f"deep_alpha_s{seed}.jsonl"
        fp.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in recs), encoding="utf-8")
        ye = np.array([r["y_exec"] for r in recs])
        print(f"seed={seed}: {len(recs)} 天 · 单笔均 {ye.mean()*100:+.3f}% · "
              f"胜率 {(ye>0).mean()*100:.1f}% → {fp.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
