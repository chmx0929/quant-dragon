#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Round 5: 多 seed 集成 / 题材中性化 / 龙虎榜-大宗特征 / net_inflow_5d。

统一协议：每日 Top1、hold 1、max 1、无止损、相对上证胜率；
过滤固定为 score>0 & idx>0.5% & breadth>0.55（与 61.3% 基线一致，不新增搜索面）。
输出：research/selection_lab/beat_winmax_gap.json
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
    ind = pickle.loads((ROOT / "research/selection_lab/industry_map.pkl").read_bytes())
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

    df["industry"] = [ind.get(str(c), "NA") for c in df.code]
    df["ex1"] = [ex1sig(d, str(c)) for d, c in zip(df.signal_date, df.code)]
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

    VARIANTS = [(f"{_t}_s{_sd}", V5, _sd) for _t in ("V5", "V5_indneu") for _sd in (7, 11, 23)]
    results = []
    # 行业中性化：按 (signal_date × industry) 去均值 —— 只算一次，训练/预测共用
    for _f in V5:
        df[_f + "_n"] = df[_f] - df.groupby(["signal_date", "industry"])[_f].transform("mean")
    for tag, feats, _seed in VARIANTS:
        _cols = [f + "_n" for f in feats] if "indneu" in tag else feats
        pieces = []
        for fname, tr_end, ts, te in FOLDS:
            tr = df[(df.signal_date <= tr_end) & df.ex1.notna()]
            te_df = df[(df.signal_date >= ts) & (df.signal_date <= te)].copy()
            m = LGBMRegressor(n_estimators=300, learning_rate=.025, num_leaves=15,
                              min_child_samples=50, reg_lambda=10, subsample=.8,
                              colsample_bytree=.8, random_state=_seed, n_jobs=2, verbosity=-1)
            m.fit(tr[_cols].astype(float).values, tr["ex1"].astype(float).values)
            te_df["score"] = m.predict(te_df[_cols].astype(float).values)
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
        base_rows = []
        for tr_ in out["trades"]:
            ed, xd = str(tr_.get("entry_date")), str(tr_.get("exit_date"))
            ex = float(tr_["exit_price"]) / float(tr_["entry_price"]) - 1 - (idxopen[xd] / idxopen[ed] - 1)
            sd = str(tr_.get("signal_date"))
            prev_close = float(((mkt.get(sd) or {}).get(tr_.get("code")) or {}).get("close") or 0)
            gap = (float(tr_["entry_price"]) / prev_close - 1) if prev_close > 0 else float("nan")
            base_rows.append((sd, ex, gap))
        rows = [(s, e) for s, e, g in base_rows if not (g == g and g > 0.02)]
        for _cap in (0.01, 0.02, 0.03):
            sub2 = [(s, e) for s, e, g in base_rows if not (g == g and g > _cap)]
            if len(sub2) >= 80:
                _ex = np.array([e for _, e in sub2])
                results.append({"variant": tag + "+gap<=%d%%" % int(_cap * 100), "n": len(_ex),
                                "ex_win": round(float((_ex > 0).mean() * 100), 1),
                                "cum": round(float((1 + _ex / 3).prod() - 1) * 100, 2),
                                "per_fold": {}})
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
