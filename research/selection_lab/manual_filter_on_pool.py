#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把人工经验规则作为**生产候选池的附加过滤**来测（不是独立策略）。

规则：总市值 >= 100 亿；日线 close>MA5>MA10>MA20 且 MA20 上行；close>MA25 且上行；
      放量上涨（涨幅>0.5% 且 成交额 >1.15×前5日均额）；非涨停。
对照：不加过滤（原始 rows_prod 池 + LGBM 排序 + 同一执行）。
输出：research/selection_lab/manual_filter_on_pool.json
"""
from __future__ import annotations
import json, pickle, re, sys
from pathlib import Path
import numpy as np
import pandas as pd
from lightgbm import LGBMRegressor
from quant.backtest.short_horizon import ShortConfig, simulate

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
ROWS = ROOT / "research/selection_lab/rows_prod.pkl"
CACHE = ROOT / "data/backtest/cache/marketx_20220104_20261127.pkl"
OUT = ROOT / "research/selection_lab/manual_filter_on_pool.json"
V5 = ["dist20", "ma20_abs", "lnamt", "vr", "pct", "mom3", "ret5", "close_pos", "heat",
      "rel_pct", "turnover", "lncirc", "atr_pct", "gap", "idx_pct", "regime_up",
      "regime_down", "c3_rank"]
FOLDS = [("2025H1", "20241231", "20250101", "20250630"),
         ("2025H2", "20250630", "20250701", "20251231"),
         ("2026", "20251231", "20260101", "20261127")]


def load_basic():
    best = None
    for p in (ROOT / "data" / "alt").glob("basic_*.pkl"):
        m = re.fullmatch(r"basic_(\d{8})-(\d{8})\.pkl", p.name)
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
    basic = load_basic()
    import scripts.backtest_plan_portfolio as B
    pro = B.TX._pro()
    idx = pro.index_daily(ts_code="000001.SH", start_date=days[0], end_date=days[-1]).sort_values("trade_date")
    iopen = {str(r["trade_date"]): float(r["open"]) for _, r in idx.iterrows()}
    breadth = {d: float(np.mean([1.0 if float(q.get("pct_chg") or 0) > 0 else 0.0
                                 for q in mkt[d].values()])) for d in days if d in mkt}

    def ex1(sig_day, code):
        i = di.get(sig_day)
        if i is None or i + 2 >= len(days):
            return np.nan
        ed, xd = days[i+1], days[i+2]
        q0 = (mkt.get(ed) or {}).get(code); q1 = (mkt.get(xd) or {}).get(code)
        if not q0 or not q1:
            return np.nan
        try:
            return (float(q1["open"])/float(q0["open"]) - 1) - (iopen[xd]/iopen[ed] - 1)
        except (KeyError, TypeError, ValueError):
            return np.nan

    df["ex1"] = [ex1(d, str(c)) for d, c in zip(df.signal_date, df.code)]
    df["breadth"] = df.signal_date.map(breadth)

    def manual_ok(row):
        d, c = row.signal_date, str(row.code)
        i = di.get(d)
        if i is None or i < 30:
            return False
        b = (basic.get(d) or {}).get(c) or {}
        mv = float(b.get("total_mv") or 0) * 1e4
        if mv < 1e10:
            return False
        closes = []
        for k in range(i-30, i+1):
            q = (mkt.get(days[k]) or {}).get(c)
            if not q:
                return False
            closes.append(float(q["close"]))
        if len(closes) < 31:
            return False
        ma5 = np.mean(closes[-5:]); ma10 = np.mean(closes[-10:])
        ma20 = np.mean(closes[-20:]); ma20p = np.mean(closes[-25:-5])
        ma25 = np.mean(closes[-25:]); ma25p = np.mean(closes[-30:-5])
        pct = closes[-1]/closes[-2] - 1
        amts = [float(((mkt.get(days[k]) or {}).get(c) or {}).get("amount") or 0) for k in range(i-5, i)]
        amt_today = float(((mkt.get(d) or {}).get(c) or {}).get("amount") or 0)
        if not (closes[-1] > ma5 > ma10 > ma20 and ma20 > ma20p):
            return False
        if not (closes[-1] > ma25 and ma25 > ma25p):
            return False
        if not (0.005 < pct < 0.095):
            return False
        if not (amt_today > 1.15*np.mean(amts) if amts else False):
            return False
        return True

    df["manual_ok"] = df.apply(manual_ok, axis=1)
    print(f"[manual filter] pass {int(df.manual_ok.sum())}/{len(df)} "
          f"({df.manual_ok.mean()*100:.1f}%) by day avg {df.groupby('signal_date').manual_ok.sum().mean():.2f}")

    results = []
    for mode in ("pool_all", "pool_manual"):
        for seed in (7, 11, 23):
            pieces = []
            for fname, tr_end, ts, te in FOLDS:
                tr = df[(df.signal_date <= tr_end) & df.ex1.notna()]
                te_df = df[(df.signal_date >= ts) & (df.signal_date <= te)].copy()
                m = LGBMRegressor(n_estimators=300, learning_rate=.025, num_leaves=15,
                                  min_child_samples=50, reg_lambda=10, subsample=.8,
                                  colsample_bytree=.8, random_state=seed, n_jobs=2, verbosity=-1)
                m.fit(tr[V5].astype(float).values, tr["ex1"].astype(float).values)
                te_df["score"] = m.predict(te_df[V5].astype(float).values)
                if mode == "pool_manual":
                    te_df = te_df[te_df.manual_ok]
                te_df = te_df[(te_df.score > 0) & (te_df.idx_pct > 0.5) & (te_df.breadth > 0.55)]
                pieces.append(te_df[["signal_date", "code", "theme", "score", "amount_yuan"]])
            t = pd.concat(pieces, ignore_index=True) if pieces else pd.DataFrame()
            sig = {}
            for day, g in t.groupby("signal_date"):
                g = g.sort_values("score", ascending=False).head(1)
                if g.empty:
                    continue
                r = g.iloc[0]
                sig[di[day]] = [{"code": r["code"], "theme": r["theme"], "signal_date": day,
                                 "amount_yuan": float(r.get("amount_yuan") or 0)}]
            if not sig:
                continue
            out = simulate(days, mkt, sig, ShortConfig(hold_days=1, capital=1_000_000, max_positions=1,
                                                       per_theme=1, stop_pct=0.0, exit_mode="open"))
            exs = []
            for tr_ in out["trades"]:
                ed, xd = str(tr_.get("entry_date")), str(tr_.get("exit_date"))
                exs.append(float(tr_["exit_price"])/float(tr_["entry_price"]) - 1 - (iopen[xd]/iopen[ed] - 1))
            ex = np.array(exs)
            results.append({"mode": mode, "seed": seed, "n": len(ex),
                            "ex_win": round(float((ex > 0).mean()*100), 1),
                            "cum": round(float((1+ex/3).prod()-1)*100, 2)})
            print(f"{mode:12s} s{seed:<3d} n={len(ex):3d} win={results[-1]['ex_win']:5.1f}%")

    OUT.write_text(json.dumps({"generated_at": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
                               "results": results}, ensure_ascii=False, indent=2), encoding="utf-8")
    print("OK", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
