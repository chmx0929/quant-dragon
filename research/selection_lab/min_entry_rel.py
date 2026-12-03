#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""当前线上口径 + VWAP 买点 的完整回测（相对上证）。

信号：LGBM(V5, seed 7) + score>0 + idx>0.5% + breadth>0.55（与 top1_winmax 完全一致）
入场：A 开盘 / B 10:30 / C 回踩 VWAP / D 回踩 -0.5%
出场：T+2 开盘（hold 1）
统计：相对胜率、平均单笔超额、绝对累计、同期上证
输出：research/selection_lab/min_entry_rel.json
"""
from __future__ import annotations
import json, pickle, sys, time
from pathlib import Path
import numpy as np
import pandas as pd
from lightgbm import LGBMRegressor

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
ROWS = ROOT / "research/selection_lab/rows_prod.pkl"
CACHE = ROOT / "data/backtest/cache/marketx_20220104_20261127.pkl"
OUT = ROOT / "research/selection_lab/min_entry_rel.json"
V5 = ["dist20", "ma20_abs", "lnamt", "vr", "pct", "mom3", "ret5", "close_pos", "heat",
      "rel_pct", "turnover", "lncirc", "atr_pct", "gap", "idx_pct", "regime_up",
      "regime_down", "c3_rank"]
FOLDS = [("2025H1", "20241231", "20250101", "20250630"),
         ("2025H2", "20250630", "20250701", "20251231"),
         ("2026", "20251231", "20260101", "20261127")]
COST = 0.0026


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
    iclose = {str(r["trade_date"]): float(r["close"]) for _, r in idx.iterrows()}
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
    df = df[df.ex1.notna()]

    sig = []
    for fname, tr_end, ts, te in FOLDS:
        tr = df[df.signal_date <= tr_end]
        te_df = df[(df.signal_date >= ts) & (df.signal_date <= te)].copy()
        m = LGBMRegressor(n_estimators=300, learning_rate=.025, num_leaves=15, min_child_samples=50,
                          reg_lambda=10, subsample=.8, colsample_bytree=.8, random_state=7,
                          n_jobs=2, verbosity=-1)
        m.fit(tr[V5].astype(float).values, tr["ex1"].astype(float).values)
        te_df["score"] = m.predict(te_df[V5].astype(float).values)
        sub = te_df[(te_df.score > 0) & (te_df.idx_pct > 0.5) & (te_df.breadth > 0.55)]
        for day, g in sub.groupby("signal_date"):
            g = g.sort_values("score", ascending=False).head(1)
            r = g.iloc[0]
            sig.append((day, str(r["code"]), int(di[day])))
    print(f"[signals] {len(sig)}")

    out_rows = []
    for n, (sd, code, i) in enumerate(sig, 1):
        if i + 2 >= len(days):
            continue
        ed, xd = days[i+1], days[i+2]
        q0 = (mkt.get(ed) or {}).get(code); q1 = (mkt.get(xd) or {}).get(code)
        if not q0 or not q1:
            continue
        e_open = float(q0["open"]); exitp = float(q1["open"])
        if e_open <= 0 or exitp <= 0:
            continue
        ir = iopen[xd]/iopen[ed] - 1
        rec = {"date": sd, "code": code, "idx_ret": ir}
        rec["ret_open"] = exitp/e_open - 1 - COST
        try:
            bars = pro.stk_mins(ts_code=code, freq="5min",
                                start_date=f"{ed[:4]}-{ed[4:6]}-{ed[6:]} 09:30:00",
                                end_date=f"{ed[:4]}-{ed[4:6]}-{ed[6:]} 15:00:00")
            time.sleep(0.06)
        except Exception:  # noqa: BLE001
            bars = None
        if bars is not None and len(bars):
            bars = bars.sort_values("trade_time")
            cut = bars[bars["trade_time"] <= f"{ed[:4]}-{ed[4:6]}-{ed[6:]} 10:30:00"]
            if len(cut):
                vol = cut["vol"].astype(float).values
                cl = cut["close"].astype(float).values
                lo = cut["low"].astype(float).values
                if vol.sum() > 0:
                    vwap = float((cl*vol).sum()/vol.sum())
                    rec["ret_1030"] = exitp/float(cl[-1]) - 1 - COST
                    hit = next((float(cl[k]) for k in range(len(cut)) if lo[k] <= vwap), None)
                    if hit:
                        rec["ret_vwap"] = exitp/hit - 1 - COST
        out_rows.append(rec)
        if n % 20 == 0:
            print(f"  {n}/{len(sig)}", flush=True)

    res = {}
    for key, label in (("ret_open", "A 开盘（现行回测）"), ("ret_1030", "B 10:30"),
                       ("ret_vwap", "C 回踩VWAP")):
        vals = [(r[key], r["idx_ret"]) for r in out_rows if r.get(key) == r.get(key)]
        if not vals:
            continue
        ret = np.array([v[0] for v in vals]); ir = np.array([v[1] for v in vals])
        ex = (ret + COST) - ir   # 与 top1_winmax 同口径：超额不含成本
        res[label] = {
            "n": len(ret),
            "ex_win": round(float((ex > 0).mean()*100), 1),
            "ex_mean": round(float(ex.mean()*100), 3),
            "raw_win": round(float((ret > 0).mean()*100), 1),
            "cum": round(float((1+ret).prod() - 1)*100, 2),
            "idx_cum": round(float((1+ir).prod() - 1)*100, 2),
        }
    OUT.write_text(json.dumps({"generated_at": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
                               "results": res}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=1))
    print("OK", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
