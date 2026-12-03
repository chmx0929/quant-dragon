#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Round 5: 多 seed 集成 / 题材中性化 / 龙虎榜-大宗特征 / net_inflow_5d。

统一协议：每日 Top1、hold 1、max 1、无止损、相对上证胜率；
过滤固定为 score>0 & idx>0.5% & breadth>0.55（与 61.3% 基线一致，不新增搜索面）。
输出：research/selection_lab/beat_winmax_h2.json
"""
from __future__ import annotations

import json
import pickle
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from lightgbm import LGBMRegressor
from quant.backtest.short_horizon import ShortConfig, simulate

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
ROWS = ROOT / "research/selection_lab/rows_prod.pkl"
CACHE = ROOT / "data/backtest/cache/marketx_20220104_20261127.pkl"
OUT = ROOT / "research/selection_lab/beat_winmax_r5.json"
V5 = ["dist20", "ma20_abs", "lnamt", "vr", "pct", "mom3", "ret5", "close_pos", "heat",
      "rel_pct", "turnover", "lncirc", "atr_pct", "gap", "idx_pct", "regime_up",
      "regime_down", "c3_rank"]
FOLDS = [("2025H1", "20241231", "20250101", "20250630"),
         ("2025H2", "20250630", "20250701", "20251231"),
         ("2026", "20251231", "20260101", "20261127")]


def load_flow():
    cands = []
    for p in (ROOT / "data" / "alt").glob("flow_*.pkl"):
        m = re.fullmatch(r"flow_(\d{8})-(\d{8})\.pkl", p.name)
        if m:
            cands.append((m.group(2), m.group(1), p))
    end = max(c[0] for c in cands)
    path = min((c for c in cands if c[0] == end), key=lambda c: c[1])[2]
    return pickle.loads(path.read_bytes())


def main() -> int:
    obj = pickle.loads(ROWS.read_bytes())
    days = list(obj["days"])
    di = {d: i for i, d in enumerate(days)}
    df = pd.DataFrame([r for d in sorted(obj["rows"]) for r in obj["rows"][d]])
    df["signal_date"] = df["signal_date"].astype(str)
    mkt = pickle.loads(CACHE.read_bytes())
    import scripts.backtest_plan_portfolio as B
    pro = B.TX._pro()
    idx = pro.index_daily(ts_code="000001.SH", start_date=days[0], end_date=days[-1]).sort_values("trade_date")
    idxopen = {str(r["trade_date"]): float(r["open"]) for _, r in idx.iterrows()}
    breadth = {d: float(np.mean([1.0 if float(q.get("pct_chg") or 0) > 0 else 0.0
                                 for q in mkt[d].values()])) for d in days if d in mkt}

    def ex1sig(sig_day, code):
        i = di.get(sig_day)
        if i is None or i + 2 >= len(days):
            return np.nan
        ed, xd = days[i + 1], days[i + 2]
        q0, q1 = (mkt.get(ed) or {}).get(code), (mkt.get(xd) or {}).get(code)
        if not q0 or not q1:
            return np.nan
        try:
            e, x = float(q0["open"]), float(q1["open"])
            return (x / e - 1) - (idxopen[xd] / idxopen[ed] - 1)
        except (KeyError, TypeError, ValueError):
            return np.nan

    def ex2sig(sig_day, code):
        i = di.get(sig_day)
        if i is None or i + 3 >= len(days):
            return np.nan
        ed, xd = days[i + 1], days[i + 3]
        q0, q1 = (mkt.get(ed) or {}).get(code), (mkt.get(xd) or {}).get(code)
        if not q0 or not q1:
            return np.nan
        try:
            e, x = float(q0["open"]), float(q1["open"])
            return (x / e - 1) - (idxopen[xd] / idxopen[ed] - 1)
        except (KeyError, TypeError, ValueError):
            return np.nan

    df["ex1"] = [ex1sig(d, str(c)) for d, c in zip(df.signal_date, df.code)]
    df["ex2"] = [ex2sig(d, str(c)) for d, c in zip(df.signal_date, df.code)]
    df["breadth"] = df.signal_date.map(breadth)
    flow = load_flow()
    fdays = sorted(flow)

    def lhb_bt(sd, code):
        prev = [d for d in fdays if d <= sd]
        if not prev:
            return np.nan, np.nan
        cur = (flow.get(prev[-1]) or {}).get(code) or {}
        lhb = cur.get("lhb")
        bt = cur.get("bt")
        return (float(lhb) if lhb is not None else np.nan,
                float(bt) if bt is not None else np.nan)

    lb = [lhb_bt(d, str(c)) for d, c in zip(df.signal_date, df.code)]
    df["lhb"] = [x[0] for x in lb]
    df["bt"] = [x[1] for x in lb]
    print(f"[data] lhb coverage {df.lhb.notna().mean():.1%}, bt {df.bt.notna().mean():.1%}, "
          f"nif5 {df.net_inflow_5d.notna().mean():.1%}")

    VARIANTS = []
    for _tag, _cols in (("V5", V5), ("V5_h2label", V5), ("V5_h2label+nif5", V5 + ["net_inflow_5d"])):
        for _sd in (7, 11, 23):
            VARIANTS.append((f"{_tag}_s{_sd}", _cols, 1, "raw"))
    results = []
    for tag, feats, nseed, mode in VARIANTS:
        pieces = []
        for fname, tr_end, ts, te in FOLDS:
            tr = df[(df.signal_date <= tr_end) & df.ex1.notna()]
            te_df = df[(df.signal_date >= ts) & (df.signal_date <= te)].copy()
            preds = []
            for k in range(nseed):
                _seed = int(tag.rsplit("_s", 1)[1]) if nseed == 1 else 7 + k
                m = LGBMRegressor(n_estimators=300, learning_rate=.025, num_leaves=15,
                                  min_child_samples=50, reg_lambda=10, subsample=.8,
                                  colsample_bytree=.8, random_state=_seed, n_jobs=2, verbosity=-1)
                _lab = "ex2" if "_h2label" in tag else "ex1"
                _tr = tr[tr[_lab].notna()] if _lab == "ex2" else tr
                m.fit(_tr[feats].astype(float).values, _tr[_lab].astype(float).values)
                preds.append(m.predict(te_df[feats].astype(float).values))
            if nseed == 1:
                te_df["score"] = preds[0]
            else:
                rk = np.mean([pd.Series(p).rank(pct=True).values for p in preds], axis=0)
                te_df["score"] = rk
            if mode == "theme":
                te_df["score"] = te_df["score"] - te_df.groupby(["signal_date", "theme"])["score"].transform("mean")
            pieces.append(te_df[["signal_date", "code", "theme", "score", "idx_pct", "breadth", "amount_yuan"]])
        t = pd.concat(pieces, ignore_index=True)
        sub = t[(t.score > 0) & (t.idx_pct > 0.5) & (t.breadth > 0.55)]
        sig = {}
        for day, g in sub.groupby("signal_date"):
            g = g.sort_values("score", ascending=False).head(1)
            if g.empty:
                continue
            r = g.iloc[0]
            sig[di[day]] = [{"code": r["code"], "theme": r["theme"], "signal_date": day,
                             "amount_yuan": float(r.get("amount_yuan") or 0)}]
        out = simulate(days, mkt, sig, ShortConfig(hold_days=1, capital=1_000_000, max_positions=1,
                                                   per_theme=1, stop_pct=0.0, exit_mode="open"))
        rows = []
        for tr_ in out["trades"]:
            ed, xd = str(tr_.get("entry_date")), str(tr_.get("exit_date"))
            ex = float(tr_["exit_price"]) / float(tr_["entry_price"]) - 1 - (idxopen[xd] / idxopen[ed] - 1)
            rows.append((str(tr_.get("signal_date")), ex))
        ex = np.array([r[1] for r in rows])
        folds = {}
        for f_, _, ts2, te2 in FOLDS:
            s2 = [e for d, e in rows if ts2 <= d <= te2]
            if s2:
                folds[f_] = round(float((np.array(s2) > 0).mean() * 100), 1)
        results.append({"variant": tag, "n": len(ex), "signals": len(sig),
                        "ex_win": round(float((ex > 0).mean() * 100), 1),
                        "cum": round(float((1 + ex / 3).prod() - 1) * 100, 2),
                        "per_fold": folds})
        print(f"{tag:22s} n={len(ex):3d} ex_win={results[-1]['ex_win']:5.1f}% {folds}")

    OUT.write_text(json.dumps({"generated_at": pd.Timestamp.now().isoformat(timespec="seconds"),
                               "results": results}, ensure_ascii=False, indent=2), encoding="utf-8")
    print("OK", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
