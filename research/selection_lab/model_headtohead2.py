#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""线上协议下的模型头对头：LGBM(V5) vs Ridge(V5) vs Ridge(sel3=+lg/lg_days/roe)。

协议：每日 Top1、hold 1、1 仓、无止损、含成本；过滤 score>0 & idx>0.5% & breadth>0.55
LGBM 取 20 个种子均值（消除单种子运气）；Ridge 确定性。
输出：research/selection_lab/model_headtohead2.json
"""
from __future__ import annotations
import json, pickle, re, sys
from pathlib import Path
import numpy as np
import pandas as pd
from lightgbm import LGBMRegressor
from sklearn.impute import SimpleImputer
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from quant.backtest.short_horizon import ShortConfig, simulate

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
ROWS = ROOT / "research/selection_lab/rows_prod.pkl"
CACHE = ROOT / "data/backtest/cache/marketx_20220104_20261127.pkl"
OUT = ROOT / "research/selection_lab/model_headtohead.json"
V5 = ["dist20", "ma20_abs", "lnamt", "vr", "pct", "mom3", "ret5", "close_pos", "heat",
      "rel_pct", "turnover", "lncirc", "atr_pct", "gap", "idx_pct", "regime_up",
      "regime_down", "c3_rank"]
SEL3 = V5 + ["lg", "lg_days", "roe"]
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
    p = pickle.loads(ROWS.read_bytes())
    days = [str(x) for x in p["days"]]
    di = {d: i for i, d in enumerate(days)}
    rows = []
    for k, lst in p["rows"].items():
        d = days[int(k)]
        for r in lst:
            x = dict(r); x["signal_date"] = d; rows.append(x)
    df = pd.DataFrame(rows)
    mkt = {str(k): v for k, v in pickle.loads(CACHE.read_bytes()).items()}
    import scripts.backtest_plan_portfolio as B
    pro = B.TX._pro()
    idx = pro.index_daily(ts_code="000001.SH", start_date=days[0], end_date=days[-1]).sort_values("trade_date")
    iopen = {str(r["trade_date"]): float(r["open"]) for _, r in idx.iterrows()}
    breadth = {d: float(np.mean([1.0 if float(q.get("pct_chg") or 0) > 0 else 0.0
                                 for q in mkt[d].values()])) for d in days if d in mkt}

    def ex1(d, c):
        i = di.get(d)
        if i is None or i + 2 >= len(days):
            return np.nan
        ed, xd = days[i+1], days[i+2]
        q0 = (mkt.get(ed) or {}).get(c); q1 = (mkt.get(xd) or {}).get(c)
        if not q0 or not q1:
            return np.nan
        try:
            return (float(q1["open"])/float(q0["open"]) - 1) - (iopen[xd]/iopen[ed] - 1)
        except (KeyError, TypeError, ValueError):
            return np.nan

    df["ex1"] = [ex1(d, str(c)) for d, c in zip(df.signal_date, df.code)]
    df["breadth"] = df.signal_date.map(breadth)

    # 资金流 + ROE（sel3 用）
    flow = load_panel("flow")
    fdays = sorted(flow)

    def flow_vals(sd, code):
        prev = [d for d in fdays if d <= sd]
        if not prev:
            return np.nan, np.nan
        cur = (flow.get(prev[-1]) or {}).get(code) or {}
        lg = cur.get("lg")
        cnt = 0
        for d in reversed(prev[-6:]):
            v = ((flow.get(d) or {}).get(code) or {}).get("lg")
            if v is not None and float(v) > 0:
                cnt += 1
            else:
                break
        return (float(lg) if lg is not None else np.nan), float(cnt)

    try:
        from quant.screen.pit_fund import PitFund
        pf = PitFund()
    except Exception:  # noqa: BLE001
        pf = None
    roe_cache = {}

    def roe_of(sd, code):
        if pf is None:
            return np.nan
        m = roe_cache.get(sd)
        if m is None:
            try:
                snap = pf.snapshot(sd)
                m = {c: float(v["roe"]) for c, v in snap.items() if v.get("roe") is not None}
            except Exception:  # noqa: BLE001
                m = {}
            roe_cache[sd] = m
        return m.get(code, np.nan)

    fv = [flow_vals(d, str(c)) for d, c in zip(df.signal_date, df.code)]
    df["lg"] = [x[0] for x in fv]
    df["lg_days"] = [x[1] for x in fv]
    df["roe"] = [roe_of(d, str(c)) for d, c in zip(df.signal_date, df.code)]
    print("[cover] lg %.1f%% roe %.1f%%" % (df.lg.notna().mean()*100, df.roe.notna().mean()*100))

    def run_model(model_kind, feats, seed=7, use_filter=True):
        sig = {}
        for fname, tr_end, ts, te in FOLDS:
            tr = df[(df.signal_date <= tr_end) & df.ex1.notna()]
            te_df = df[(df.signal_date >= ts) & (df.signal_date <= te)].copy()
            if model_kind == "lgbm":
                m = LGBMRegressor(n_estimators=300, learning_rate=.025, num_leaves=15,
                                  min_child_samples=50, reg_lambda=10, subsample=.8,
                                  colsample_bytree=.8, random_state=seed, n_jobs=2, verbosity=-1)
            else:
                m = make_pipeline(SimpleImputer(strategy="median"), StandardScaler(), Ridge(alpha=100.0))
            m.fit(tr[feats].astype(float).values, tr["ex1"].astype(float).values)
            te_df["score"] = m.predict(te_df[feats].astype(float).values)
            sub = te_df
            if use_filter:
                sub = sub[(sub.score > 0) & (sub.idx_pct > 0.5) & (sub.breadth > 0.55)]
            for day, g in sub.groupby("signal_date"):
                g = g.sort_values("score", ascending=False).head(1)
                if g.empty:
                    continue
                r = g.iloc[0]
                sig[di[day]] = [{"code": r["code"], "theme": r["theme"], "signal_date": day,
                                 "amount_yuan": float(r.get("amount_yuan") or 0)}]
        out = simulate(days, mkt, sig, ShortConfig(hold_days=1, capital=1_000_000, max_positions=1,
                                                   per_theme=1, stop_pct=0.0, exit_mode="open"))
        exs = []
        for t in out["trades"]:
            ed, xd = str(t.get("entry_date")), str(t.get("exit_date"))
            exs.append(float(t["exit_price"])/float(t["entry_price"]) - 1 - (iopen[xd]/iopen[ed] - 1))
        ex = np.array(exs)
        return {"n": len(ex), "ex_win": round(float((ex > 0).mean()*100), 1),
                "ex_mean": round(float(ex.mean()*100), 3),
                "cum": round(float((1+ex/3).prod()-1)*100, 2),
                "raw_win": out.get("win_pct"),
                "abs_ret": out.get("return_pct")}

    res = {}
    lgbm_runs = [run_model("lgbm", V5, seed=s) for s in range(5)]
    print("[lgbm runs]", [(r["ex_win"], r["ex_mean"], r["cum"]) for r in lgbm_runs])
    res["LGBM_V5_5seeds"] = {
        "ex_win_mean": round(float(np.mean([r["ex_win"] for r in lgbm_runs])), 1),
        "ex_win_range": [min(r["ex_win"] for r in lgbm_runs), max(r["ex_win"] for r in lgbm_runs)],
        "n_mean": round(float(np.mean([r["n"] for r in lgbm_runs])), 1),
        "ex_mean_mean": round(float(np.mean([r["ex_mean"] for r in lgbm_runs])), 3),
        "cum_mean": round(float(np.mean([r["cum"] for r in lgbm_runs])), 2),
        "runs": lgbm_runs,
    }
    res["LGBM_V5_seed7"] = run_model("lgbm", V5, seed=7)
    res["Ridge_V5"] = run_model("ridge", V5)
    res["Ridge_sel3"] = run_model("ridge", SEL3)
    for k, v in res.items():
        print(k, json.dumps(v, ensure_ascii=False))

    OUT.write_text(json.dumps({"generated_at": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
                               "results": res}, ensure_ascii=False, indent=2), encoding="utf-8")
    print("OK", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
