#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""低吸方案扩样本（2024-2026，目标 200+ 笔）：训练用 rows_hist(2022+)，测试用 rows_prod 候选。

口径：LGBM(V5) 走 walk-forward（2024 折用 2022-2023 训练，2025 折用 ≤2024，2026 折用 ≤2025）
过滤：score>0（生产核心；市场闸门另给一列）
执行：开盘 / VWAP / VWAP+破位不买；出场 T+2 开盘；相对上证超额；含成本
输出：research/selection_lab/vwap_cross_ext.json
"""
from __future__ import annotations
import json, pickle, sys, time
from pathlib import Path
import numpy as np
import pandas as pd
from lightgbm import LGBMRegressor

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
HIST = ROOT / "research/selection_lab/llm_deep_v2/rows_hist.pkl"
PROD = ROOT / "research/selection_lab/rows_prod.pkl"
CACHE = ROOT / "data/backtest/cache/marketx_20220104_20261127.pkl"
OUT = ROOT / "research/selection_lab/lowabsorb_ext.json"
V5 = ["dist20", "ma20_abs", "lnamt", "vr", "pct", "mom3", "ret5", "close_pos", "heat",
      "rel_pct", "turnover", "lncirc", "atr_pct", "gap", "idx_pct", "regime_up",
      "regime_down", "c3_rank"]
FOLDS = [("2024", "20231231", "20240101", "20241231"),
         ("2025", "20241231", "20250101", "20251231"),
         ("2026", "20251231", "20260101", "20261127")]
COST = 0.0026


def main() -> int:
    h = pickle.loads(HIST.read_bytes())
    hd = [str(x) for x in h["days"]]
    hrows = []
    for k, lst in h["pt1"].items():
        for r in lst:
            x = dict(r); x["signal_date"] = hd[k]; hrows.append(x)
    dh = pd.DataFrame(hrows)
    p = pickle.loads(PROD.read_bytes())
    pd_days = [str(x) for x in p["days"]]
    di = {d: i for i, d in enumerate(pd_days)}
    prows = []
    for k, lst in p["rows"].items():
        d = pd_days[int(k)]
        for r in lst:
            x = dict(r); x["signal_date"] = d; prows.append(x)
    dp = pd.DataFrame(prows)

    mkt = {str(k): v for k, v in pickle.loads(CACHE.read_bytes()).items()}
    days = sorted(mkt)
    import scripts.backtest_plan_portfolio as B
    pro = B.TX._pro()
    idx = pro.index_daily(ts_code="000001.SH", start_date="20220101", end_date="20261127").sort_values("trade_date")
    iopen = {str(r["trade_date"]): float(r["open"]) for _, r in idx.iterrows()}
    breadth = {d: float(np.mean([1.0 if float(q.get("pct_chg") or 0) > 0 else 0.0
                                 for q in mkt[d].values()])) for d in days if d in mkt}

    def ex1(sig_day, code, day_list, di_map):
        i = di_map.get(sig_day)
        if i is None or i + 2 >= len(day_list):
            return np.nan
        ed, xd = day_list[i+1], day_list[i+2]
        q0 = (mkt.get(ed) or {}).get(code); q1 = (mkt.get(xd) or {}).get(code)
        if not q0 or not q1:
            return np.nan
        try:
            return (float(q1["open"])/float(q0["open"]) - 1) - (iopen[xd]/iopen[ed] - 1)
        except (KeyError, TypeError, ValueError):
            return np.nan

    dh["ex1"] = [ex1(d, str(c), days, {x: i for i, x in enumerate(days)}) for d, c in zip(dh.signal_date, dh.code)]
    dp["ex1"] = [ex1(d, str(c), pd_days, di) for d, c in zip(dp.signal_date, dp.code)]
    dp["breadth"] = dp.signal_date.map(breadth)
    print("[data] hist", len(dh), "prod", len(dp))

    sig = []
    for fname, tr_end, ts, te in FOLDS:
        tr = dh[(dh.signal_date <= tr_end) & dh.ex1.notna()]
        if len(tr) < 300:
            continue
        te_df = dp[(dp.signal_date >= ts) & (dp.signal_date <= te)].copy()
        if te_df.empty:
            continue
        m = LGBMRegressor(n_estimators=300, learning_rate=.025, num_leaves=15, min_child_samples=50,
                          reg_lambda=10, subsample=.8, colsample_bytree=.8, random_state=7,
                          n_jobs=2, verbosity=-1)
        m.fit(tr[V5].astype(float).values, tr["ex1"].astype(float).values)
        te_df["score"] = m.predict(te_df[V5].astype(float).values)
        sub = te_df[te_df.score > 0]
        for day, g in sub.groupby("signal_date"):
            g = g.sort_values("score", ascending=False).head(1)
            r = g.iloc[0]
            gate = bool(float(r["idx_pct"]) > 0.5 and float(r["breadth"]) > 0.55)
            sig.append((day, str(r["code"]), int(di[day]), gate))
    print(f"[signals] {len(sig)}（其中过市场闸门 {sum(1 for x in sig if x[3])}）")

    rows = []
    for n, (sd, code, i, gate) in enumerate(sig, 1):
        if i + 2 >= len(pd_days):
            continue
        ed, xd = pd_days[i+1], pd_days[i+2]
        q0 = (mkt.get(ed) or {}).get(code); q1 = (mkt.get(xd) or {}).get(code)
        if not q0 or not q1:
            continue
        e_open = float(q0["open"]); exitp = float(q1["open"])
        if e_open <= 0 or exitp <= 0:
            continue
        ir = iopen[xd]/iopen[ed] - 1
        rec = {"date": sd, "code": code, "gate": gate, "ex_open": exitp/e_open - 1 - COST - ir}
        try:
            bars = pro.stk_mins(ts_code=code, freq="5min",
                                start_date=f"{ed[:4]}-{ed[4:6]}-{ed[6:]} 09:30:00",
                                end_date=f"{ed[:4]}-{ed[4:6]}-{ed[6:]} 10:30:00")
            time.sleep(0.05)
        except Exception:  # noqa: BLE001
            bars = None
        if bars is not None and len(bars):
            b = bars.sort_values("trade_time").reset_index(drop=True)
            vol = b["vol"].astype(float).values
            cl = b["close"].astype(float).values
            lo = b["low"].astype(float).values
            cum_v = np.cumsum(cl*vol); cum_w = np.cumsum(vol)
            vw = cum_v/np.maximum(cum_w, 1e-9)
            for k in range(len(b)):
                if lo[k] <= vw[k]:
                    prev_above = (cl[k-1] > vw[k-1]) if k > 0 else (float(b.iloc[0]["open"]) > vw[k])
                    rec["kind"] = "A_回踩" if prev_above else "B_反抽"
                    rec["ex_vwap"] = exitp/float(cl[k]) - 1 - COST - ir
                    break
        rows.append(rec)
        if n % 25 == 0:
            print(f"  {n}/{len(sig)}", flush=True)

    res = {}
    for kind in ("A_回踩", "B_反抽"):
        v = np.array([r["ex_vwap"] for r in rows if r.get("kind") == kind and r.get("ex_vwap") is not None])
        if len(v):
            res[kind] = {"n": len(v), "ex_win": round(float((v > 0).mean()*100), 1),
                         "ex_mean": round(float(v.mean()*100), 3),
                         "cum": round(float((1+v/3).prod()-1)*100, 2)}
    v = np.array([r["ex_vwap"] for r in rows if r.get("ex_vwap") is not None])
    res["ALL"] = {"n": len(v), "ex_win": round(float((v > 0).mean()*100), 1),
                  "ex_mean": round(float(v.mean()*100), 3)}
    v2 = np.array([r["ex_open"] for r in rows if r.get("ex_open") is not None])
    res["OPEN"] = {"n": len(v2), "ex_win": round(float((v2 > 0).mean()*100), 1),
                   "ex_mean": round(float(v2.mean()*100), 3)}
    OUT.write_text(json.dumps({"generated_at": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
                               "results": res}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=1))
    print("OK", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
