#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Round 11: richer day gate (v3) — 用更全的市场上下文预测「次日候选池超额是否为正」。

特征（T 日收盘可知）：
  指数 1/5/20 日收益、20 日波动、指数距 MA20、成交额 20 日比
  市场宽度（上涨家数占比）、宽度 5 日均、宽度变化
  涨停家数、炸板率、涨停家数 5 日均
  两融余额占流通市值变化（5 日）、筹码获利盘均值（5 日）
  当日候选池规模

标签：该日 pt1 候选池的平均 ex1（T+1 开盘→T+2 开盘，相对上证）> 0
训练：只用折末 −5 日之前（walk-forward，无泄漏）

输出：research/selection_lab/daygate_v3_preds.pkl
"""
from __future__ import annotations

import pickle
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from lightgbm import LGBMClassifier

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
PROD = ROOT / "research/selection_lab/rows_prod.pkl"
CACHE = ROOT / "data/backtest/cache/marketx_20220104_20261127.pkl"
OUT = ROOT / "research/selection_lab/daygate_v3_preds.pkl"
FOLDS = [("2025H1", "20241231", "20250101", "20250630"),
         ("2025H2", "20250630", "20250701", "20251231"),
         ("2026", "20251231", "20260101", "20261127")]


def load_panel(name):
    best = None
    for p in (ROOT / "data" / "alt").glob(name + "_*.pkl"):
        m = re.fullmatch(name + r"_(\d{8})-(\d{8})\.pkl", p.name)
        if m and (best is None or m.group(2) > best[0]):
            best = (m.group(2), p)
    return pickle.loads(best[1].read_bytes()) if best else {}


def main() -> int:
    p = pickle.loads(PROD.read_bytes())
    days = [str(x) for x in p["days"]]
    di = {d: i for i, d in enumerate(days)}
    mkt = {str(k): v for k, v in pickle.loads(CACHE.read_bytes()).items()}
    import scripts.backtest_plan_portfolio as B
    pro = B.TX._pro()
    idx = pro.index_daily(ts_code="000001.SH", start_date="20220101", end_date="20261127").sort_values("trade_date")
    iclose = {str(r["trade_date"]): float(r["close"]) for _, r in idx.iterrows()}
    iopen = {str(r["trade_date"]): float(r["open"]) for _, r in idx.iterrows()}
    iamt = {str(r["trade_date"]): float(r["amount"]) for _, r in idx.iterrows()}
    mar = load_panel("margin")
    cyq = load_panel("cyq")

    # ---- 每日市场特征
    feats = {}
    for i, d in enumerate(days):
        q = mkt.get(d) or {}
        if not q:
            continue
        pcts = np.array([float(x.get("pct_chg") or 0) for x in q.values()])
        amts = np.array([float(x.get("amount") or 0) for x in q.values()])
        breadth = float((pcts > 0).mean())
        limit_up = int((pcts >= 9.8).sum())
        broken = int(((pcts >= 5) & (pcts < 9.8)).sum())
        f = {"breadth": breadth, "limit_up": limit_up, "broken_ratio": broken / max(limit_up + broken, 1),
             "mkt_pct": float(pcts.mean()), "amt_total": float(amts.sum())}
        # 指数收益
        for k in (1, 5, 20):
            if i - k >= 0 and days[i-k] in iclose and d in iclose:
                f[f"idx_ret{k}"] = iclose[d] / iclose[days[i-k]] - 1
            else:
                f[f"idx_ret{k}"] = np.nan
        # 指数 vs MA20 / 波动 / 成交额比
        prev = [iclose[days[j]] for j in range(max(0, i-19), i+1) if days[j] in iclose]
        f["idx_ma20_dev"] = (iclose[d] / np.mean(prev) - 1) if len(prev) >= 10 else np.nan
        rets = [iclose[days[j]] / iclose[days[j-1]] - 1 for j in range(max(1, i-19), i+1)
                if days[j] in iclose and days[j-1] in iclose]
        f["idx_vol20"] = float(np.std(rets)) if len(rets) >= 5 else np.nan
        amts_i = [iamt[days[j]] for j in range(max(0, i-19), i+1) if days[j] in iamt]
        f["idx_amt_ratio"] = (iamt.get(d, np.nan) / np.mean(amts_i)) if amts_i else np.nan
        # 两融 / 筹码
        mq = mar.get(d) or {}
        if mq:
            rz = [v.get("rzye") for v in mq.values() if v.get("rzye")]
            f["margin_bal"] = float(np.sum(rz)) if rz else np.nan
        else:
            f["margin_bal"] = np.nan
        cq = cyq.get(d) or {}
        if cq:
            wr = [v.get("winner_rate") for v in cq.values() if v.get("winner_rate") is not None]
            f["cyq_win_mean"] = float(np.mean(wr)) if wr else np.nan
        else:
            f["cyq_win_mean"] = np.nan
        feats[d] = f

    fd = pd.DataFrame([{"day": d, **v} for d, v in feats.items()]).sort_values("day").reset_index(drop=True)
    fd["breadth_ma5"] = fd.breadth.rolling(5).mean()
    fd["breadth_chg"] = fd.breadth - fd.breadth.shift(1)
    fd["limit_ma5"] = fd.limit_up.rolling(5).mean()
    fd["margin_chg5"] = fd.margin_bal.pct_change(5)
    fd["cyq_chg5"] = fd.cyq_win_mean.diff(5)
    fd["amt_ratio_ma5"] = fd.idx_amt_ratio.rolling(5).mean()

    # ---- 标签：候选池平均 ex1 > 0
    def ex1(sig_day, code):
        i = di.get(sig_day)
        if i is None or i + 2 >= len(days):
            return np.nan
        ed, xd = days[i+1], days[i+2]
        q0, q1 = (mkt.get(ed) or {}).get(code), (mkt.get(xd) or {}).get(code)
        if not q0 or not q1:
            return np.nan
        try:
            e, x = float(q0["open"]), float(q1["open"])
            return (x / e - 1) - (iopen[xd] / iopen[ed] - 1)
        except (KeyError, TypeError, ValueError):
            return np.nan

    lab = {}
    for k, lst in p["rows"].items():
        d = days[int(k)]
        vals = [ex1(d, str(r["code"])) for r in lst]
        vals = [v for v in vals if v == v]
        if vals:
            lab[d] = 1.0 if np.mean(vals) > 0 else 0.0
    fd["y"] = fd.day.map(lab)
    fcols = ["breadth", "limit_up", "broken_ratio", "mkt_pct", "idx_ret1", "idx_ret5",
             "idx_ret20", "idx_ma20_dev", "idx_vol20", "idx_amt_ratio", "breadth_ma5",
             "breadth_chg", "limit_ma5", "margin_chg5", "cyq_chg5", "amt_ratio_ma5"]
    print(f"[daygate v3] days={len(fd)} labeled={fd.y.notna().sum()} "
          f"features={len(fcols)}")

    out = {}
    for name, tr_end, ts, te in FOLDS:
        # purge：标签用 T+1/T+2，训练日必须早于折末 5 天（与 daygate_v2 同口径）
        _cut = sorted([d for d in fd.day if d <= tr_end])[-5:] if tr_end else []
        _cutoff = _cut[0] if _cut else tr_end
        tr = fd[(fd.day < _cutoff) & fd.y.notna()]
        te_rows = fd[(fd.day >= ts) & (fd.day <= te)]
        if len(tr) < 150 or te_rows.empty:
            print(f"[{name}] 训练不足 {len(tr)}")
            continue
        Xtr = tr[fcols].astype(float).values
        y = tr.y.astype(int).values
        if y.mean() < 0.05 or y.mean() > 0.95:
            out[name] = {"days": te_rows.day.tolist(),
                         "p": np.full(len(te_rows), float(y.mean()))}
            continue
        m = LGBMClassifier(n_estimators=300, learning_rate=0.03, num_leaves=7,
                           min_child_samples=40, subsample=0.8, colsample_bytree=0.8,
                           reg_lambda=10.0, random_state=7, n_jobs=4, verbosity=-1)
        m.fit(Xtr, y)
        pr = m.predict_proba(te_rows[fcols].astype(float).values)[:, 1]
        out[name] = {"days": te_rows.day.tolist(), "p": pr}
        print(f"[{name}] train={len(tr)} pos={y.mean():.2f} test_days={len(te_rows)} "
              f"mean_p={pr.mean():.3f}")
    OUT.write_bytes(pickle.dumps(out))
    print("OK", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
