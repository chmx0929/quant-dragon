#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""First version: probability that a currently non-limit-up stock hits its
first limit-up on the next trading day.

Training is point-in-time daily features at T close; label = T+1 pct >= board
limit.  Validation = 2026 (train <=2025); live model trains through the latest
completed day and predicts the next session.
"""
from __future__ import annotations

import json
import math
import pickle
import statistics
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from lightgbm import LGBMClassifier  # noqa: E402
from sklearn.metrics import average_precision_score, roc_auc_score  # noqa: E402

CACHE = ROOT / "data" / "backtest" / "cache"
OUT = ROOT / "data" / "plugin" / "quantbox_first_limit.json"
START = "20220104"
FEATURES = ["pct", "log_amount", "turnover", "log_circ", "dist5", "dist10", "dist20", "dist60",
            "mom5", "mom20", "mom60", "vol20", "vr", "range_pos", "breakout20", "up_days5",
            "limit_gap", "recent_limit20", "market_pct", "market_up_ratio"]
MAIN = ("600", "601", "603", "605", "000", "001", "002", "003")


def num(v, d=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


def is_st(name): return "ST" in (name or "").upper()


def board_of(code):
    n = code.split(".")[0]
    if n.startswith(("688", "689")): return "科创板", 19.8
    if n.startswith(("300", "301")): return "创业板", 19.8
    if n.startswith(("4", "8", "92")): return "北交所", 29.8
    return "主板", 9.8


def tushare_market():
    import tushare as ts
    from config.settings import tushare_token
    pro = ts.pro_api(tushare_token())
    mkt = pickle.loads(sorted(CACHE.glob("marketx_20220104_*.pkl"))[-1].read_bytes())
    days = sorted(mkt)
    latest = days[-1]
    try:
        cal = pro.trade_cal(exchange="SSE", is_open="1", start_date="20260101",
                            end_date=datetime.now().strftime("%Y%m%d"))
        latest = str(cal["cal_date"].max())
        if latest > days[-1]:
            daily = pro.daily(trade_date=latest)
            basic = pro.daily_basic(trade_date=latest, fields="ts_code,turnover_rate,circ_mv")
            bmap = {str(r["ts_code"]): r for _, r in basic.iterrows()} if basic is not None else {}
            rows = {}
            for _, r in daily.iterrows():
                code = str(r["ts_code"]); b = bmap.get(code, {})
                rows[code] = {"open": num(r.get("open")), "high": num(r.get("high")),
                              "low": num(r.get("low")), "close": num(r.get("close")),
                              "pre_close": num(r.get("pre_close")), "pct_chg": num(r.get("pct_chg")),
                              "amount": num(r.get("amount")),
                              "turnover_rate": num(b.get("turnover_rate")), "circ_mv": num(b.get("circ_mv"))}
            if len(rows) > 1000:
                mkt[latest] = rows; days.append(latest)
    except Exception as e:  # noqa: BLE001
        print("Tushare overlay failed:", e)
    return mkt, days, latest, pro


def hist(mkt, days, code, i):
    closes, highs, lows, amts = [], [], [], []
    for d in days[max(0, i - 60):i + 1]:
        q = mkt[d].get(code)
        if q is None: continue
        closes.append(num(q.get("close"))); highs.append(num(q.get("high")))
        lows.append(num(q.get("low"))); amts.append(num(q.get("amount")))
    return closes, highs, lows, amts


def row_features(q, closes, highs, lows, amts, limit_pct, market_pct, up_ratio):
    if len(closes) < 61 or len(amts) < 6: return None
    close = closes[-1]
    ma5 = sum(closes[-5:]) / 5; ma10 = sum(closes[-10:]) / 10
    ma20 = sum(closes[-20:]) / 20; ma60 = sum(closes[-60:]) / 60
    rets = [closes[j] / closes[j-1] - 1 for j in range(len(closes)-20, len(closes)) if closes[j-1]]
    prev5 = sum(amts[-6:-1]) / 5
    hi20 = max(highs[-20:]); lo20 = min(lows[-20:])
    recent = sum(1 for k in range(len(closes)-20, len(closes))
                 if closes[k] / closes[k-1] - 1 >= limit_pct / 100) if len(closes) >= 21 else 0
    return {
        "pct": num(q.get("pct_chg")), "log_amount": math.log1p(num(q.get("amount")) / 1e5),
        "turnover": num(q.get("turnover_rate")), "log_circ": math.log1p(num(q.get("circ_mv")) / 1e4),
        "dist5": close/ma5 - 1, "dist10": close/ma10 - 1, "dist20": close/ma20 - 1, "dist60": close/ma60 - 1,
        "mom5": close/closes[-6] - 1, "mom20": close/closes[-21] - 1, "mom60": close/closes[-61] - 1,
        "vol20": statistics.stdev(rets) * 100 if len(rets) > 1 else 0,
        "vr": amts[-1] / prev5 if prev5 > 0 else 0,
        "range_pos": (close - lo20) / (hi20 - lo20) if hi20 > lo20 else 0.5,
        "breakout20": close / hi20 - 1 if hi20 else 0,
        "up_days5": sum(1 for k in range(len(closes)-5, len(closes)) if closes[k] > closes[k-1]),
        "limit_gap": limit_pct - num(q.get("pct_chg")), "recent_limit20": recent,
        "market_pct": market_pct, "market_up_ratio": up_ratio,
    }


def build(mkt, days, meta, latest):
    rows = []
    predict = []
    for i, day in enumerate(days):
        if i < 61: continue
        # market stats
        main_pcts = [num(q.get("pct_chg")) for c, q in mkt[day].items()
                     if c.split(".")[0].startswith(MAIN) and not is_st(str((meta.get(c) or {}).get("name") or ""))]
        market_pct = statistics.fmean(main_pcts) if main_pcts else 0
        up_ratio = sum(1 for x in main_pcts if x > 0) / len(main_pcts) if main_pcts else 0
        for code, q in mkt[day].items():
            name = str((meta.get(code) or {}).get("name") or "")
            if is_st(name): continue
            board, limit_pct = board_of(code)
            pct = num(q.get("pct_chg"))
            if pct >= limit_pct: continue
            amount = num(q.get("amount")) / 1e5
            close = num(q.get("close"))
            if amount < 1 or close <= 2: continue
            closes, highs, lows, amts = hist(mkt, days, code, i)
            f = row_features(q, closes, highs, lows, amts, limit_pct, market_pct, up_ratio)
            if f is None: continue
            base = {"date": day, "code": code, "name": name, "board": board, "limit_pct": limit_pct,
                    "close": round(close, 3), "pct": round(pct, 2), "amount_yi": round(amount, 2),
                    "turnover": round(num(q.get("turnover_rate")), 2)}
            if i + 1 < len(days):
                nxt = mkt[days[i+1]].get(code)
                if nxt is None: continue
                label = 1 if num(nxt.get("pct_chg")) >= limit_pct else 0
                rows.append({**base, **f, "label": label, "next_date": days[i+1]})
                if day == latest:
                    predict.append({**base, **f})
            elif day == latest:
                predict.append({**base, **f})
    return pd.DataFrame(rows), pd.DataFrame(predict)


def top_hits(df, valid, k=50):
    scores = []
    for d, g in valid.groupby("date"):
        gs = g.sort_values("prob", ascending=False).head(k)
        scores.append(float(gs["label"].mean()))
    base = float(valid["label"].mean())
    return {"topk": k, "precision": round(100 * statistics.fmean(scores), 3) if scores else None,
            "base_rate_pct": round(base * 100, 3), "lift": round(statistics.fmean(scores) / base, 2) if scores and base > 0 else None,
            "days": len(scores)}


def main() -> int:
    mkt, days, latest, pro = tushare_market()
    meta = pickle.loads((CACHE / "pit_stock_meta.pkl").read_bytes())["stocks"]
    df, cur = build(mkt, days, meta, latest)
    print("rows", len(df), "dates", df["date"].nunique(), "latest", latest, "current", len(cur))
    train = df[df["date"] <= "20251231"]
    valid = df[df["date"] >= "20260101"].copy()
    model = LGBMClassifier(n_estimators=300, learning_rate=0.03, num_leaves=31, min_child_samples=100,
                           subsample=0.8, colsample_bytree=0.8, class_weight="balanced",
                           random_state=42, n_jobs=4, verbosity=-1)
    model.fit(train[FEATURES], train["label"])
    valid["prob"] = model.predict_proba(valid[FEATURES])[:, 1]
    auc = float(roc_auc_score(valid["label"], valid["prob"]))
    ap = float(average_precision_score(valid["label"], valid["prob"]))
    hits = top_hits(df, valid, 50)
    # live model trains all known labels through latest
    live = LGBMClassifier(n_estimators=300, learning_rate=0.03, num_leaves=31, min_child_samples=100,
                          subsample=0.8, colsample_bytree=0.8, class_weight="balanced",
                          random_state=42, n_jobs=4, verbosity=-1)
    live.fit(df[FEATURES], df["label"])
    if cur.empty:
        cur = df[df["date"] == latest].copy()
    cur["prob"] = live.predict_proba(cur[FEATURES])[:, 1]
    cur = cur.sort_values("prob", ascending=False).head(100)
    # next trading day
    try:
        cal = pro.trade_cal(exchange="SSE", is_open="1", start_date=latest,
                            end_date=(datetime.now() + timedelta(days=400)).strftime("%Y%m%d"))
        next_days = sorted(d for d in cal["cal_date"].astype(str).tolist() if d > latest)
        next_date = next_days[0] if next_days else ""
    except Exception:  # noqa: BLE001
        next_date = ""
    out = {"generated_at": datetime.now().isoformat(timespec="seconds"), "date": latest,
           "next_trade_date": next_date, "model": "LGBMClassifier(class_weight=balanced)",
           "features": FEATURES, "train_rows": len(df), "positive_rate_pct": round(100 * float(df["label"].mean()), 3),
           "valid_auc": round(auc, 4), "valid_ap": round(ap, 4), "valid_top50": hits,
           "predictions": cur[["code", "name", "board", "limit_pct", "prob", "close", "pct", "amount_yi", "turnover"]].to_dict("records"),
           "note": "prob 为模型分数，未做概率校准；首板事件策略 2026 Top1 -79.43%/Top3 -95.58%，概率不是交易信号。"}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in out.items() if k != "predictions"}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
