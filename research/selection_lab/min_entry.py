#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""分钟级买点对比（2026）：对同一批生产信号，比较不同入场方式的实际成交价与收益。

信号：rows_prod + LGBM(seed 7) + 生产过滤（score>0 & idx>0.5 & breadth>0.55）
入场（T+1）：
  A 开盘价（现行口径）
  B 10:30 收盘价
  C 9:30-10:30 内首次回踩 VWAP（近似均价）成交价
  D 9:30-10:30 内首次跌破「开盘价 × 0.995」的成交价
出场：T+2 开盘（hold 1），另算 T+1 收盘（日内）
输出：research/selection_lab/min_entry.json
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
OUT = ROOT / "research/selection_lab/min_entry.json"
V5 = ["dist20", "ma20_abs", "lnamt", "vr", "pct", "mom3", "ret5", "close_pos", "heat",
      "rel_pct", "turnover", "lncirc", "atr_pct", "gap", "idx_pct", "regime_up",
      "regime_down", "c3_rank"]
FOLDS = [("2025H1", "20241231", "20250101", "20250630"),
         ("2025H2", "20250630", "20250701", "20251231"),
         ("2026", "20251231", "20260101", "20261127")]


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

    res = []
    for n, (sd, code, i) in enumerate(sig, 1):
        if i + 2 >= len(days):
            continue
        ed, xd = days[i+1], days[i+2]
        q_open = (mkt.get(ed) or {}).get(code)
        q_close1 = (mkt.get(ed) or {}).get(code)
        q_exit = (mkt.get(xd) or {}).get(code)
        if not q_open or not q_exit:
            continue
        entry_open = float(q_open["open"])
        exit_px = float(q_exit["open"])
        close1 = float(q_close1["close"])
        if entry_open <= 0 or exit_px <= 0:
            continue
        ret_open = exit_px/entry_open - 1
        ret_day = close1/entry_open - 1
        # 取 5 分钟
        try:
            bars = pro.stk_mins(ts_code=code, freq="5min",
                                start_date=f"{ed[:4]}-{ed[4:6]}-{ed[6:]} 09:30:00",
                                end_date=f"{ed[:4]}-{ed[4:6]}-{ed[6:]} 15:00:00")
            time.sleep(0.08)
        except Exception:  # noqa: BLE001
            continue
        if bars is None or bars.empty:
            continue
        bars = bars.sort_values("trade_time")
        bars = bars[bars.trade_time <= f"{ed[:4]}-{ed[4:6]}-{ed[6:]} 10:30:00"]
        if bars.empty:
            continue
        px = bars["close"].astype(float).values
        amt = bars["amount"].astype(float).values
        vol = bars["vol"].astype(float).values
        vwap = float(np.sum(px*vol)/np.sum(vol)) if np.sum(vol) > 0 else entry_open
        p1030 = float(px[-1])
        # 回踩 VWAP
        hit_vwap = next((float(px[k]) for k in range(len(px)) if float(bars.iloc[k]["low"]) <= vwap), None)
        hit_pull = next((float(px[k]) for k in range(len(px)) if float(bars.iloc[k]["low"]) <= entry_open*0.995), None)
        res.append({"date": sd, "code": code,
                    "ret_open": ret_open, "ret_1030": exit_px/p1030 - 1 if p1030 > 0 else np.nan,
                    "ret_vwap": exit_px/hit_vwap - 1 if hit_vwap else np.nan,
                    "ret_pull": exit_px/hit_pull - 1 if hit_pull else np.nan,
                    "day_open": ret_day})
        if n % 20 == 0:
            print(f"  {n}/{len(sig)}", flush=True)

    out = {}
    for k, label in (("ret_open", "A 开盘"), ("ret_1030", "B 10:30"), ("ret_vwap", "C 回踩VWAP"),
                     ("ret_pull", "D 回踩-0.5%")):
        v = np.array([r[k] for r in res if r.get(k) == r.get(k)])
        if len(v):
            out[label] = {"n": len(v), "mean": round(float(v.mean()*100), 3),
                          "win": round(float((v > 0).mean()*100), 1)}
    out["_n_signals"] = len(res)
    OUT.write_text(json.dumps({"generated_at": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
                               "result": out, "rows": res}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1))
    print("OK", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
