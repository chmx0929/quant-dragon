#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Negative-control backtest for public '阿楠论股' rules.

Source: 2022-11-06 Xueqiu repost of 7 rules + public snippets.
Only post-publication data is used. This tests our formalization, not the
person's real account.
"""
from __future__ import annotations

import json
import math
import pickle
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
CACHE = ROOT / "data" / "backtest" / "cache" / "marketx_20220104_20261113.pkl"
OUT = Path(__file__).resolve().parent
MAIN = ("600", "601", "603", "605", "000", "001", "002", "003")
START = "20221107"
COST = 0.002
TOPN = 20


def load_panel():
    with CACHE.open("rb") as f:
        raw = pickle.load(f)
    frames = []
    for date, rows in raw.items():
        if not rows:
            continue
        df = pd.DataFrame.from_dict(rows, orient="index")
        df.index.name = "code"
        df["date"] = date
        df = df[df.index.str[:3].isin(MAIN)]
        if len(df):
            frames.append(df)
    p = pd.concat(frames, ignore_index=False)
    p = p.reset_index().rename(columns={"index": "code"})
    p["date"] = p["date"].astype(str)
    for c in ("open", "high", "low", "close", "pre_close", "pct_chg", "amount", "turnover_rate", "circ_mv"):
        if c in p.columns:
            p[c] = pd.to_numeric(p[c], errors="coerce").astype("float32")
    p = p.drop_duplicates(["date", "code"])
    return p


def matrices(p):
    out = {}
    for c in ("open", "high", "low", "close", "pre_close", "pct_chg", "amount"):
        out[c] = p.pivot(index="date", columns="code", values=c).sort_index()
    return out


def newey_west_t(x, lag):
    x = np.asarray(x, dtype=float)
    x = x[np.isfinite(x)]
    n = len(x)
    if n < 10:
        return float("nan"), float("nan")
    mu = x.mean()
    e = x - mu
    g0 = float((e * e).sum() / n)
    s = g0
    for l in range(1, min(lag, n - 1) + 1):
        gl = float((e[l:] * e[:-l]).sum() / n)
        s += 2 * (1 - l / (lag + 1)) * gl
    se = math.sqrt(max(s, 0) / n)
    t = mu / se if se > 0 else float("nan")
    # normal approximation
    p = math.erfc(abs(t) / math.sqrt(2)) if math.isfinite(t) else float("nan")
    return t, p


def run_signal(name, cond_fn, score_fn, horizon, freq, m, dates, market_ret):
    close, open_, low, pct, amount = m["close"], m["open"], m["low"], m["pct_chg"], m["amount"]
    ma5 = close.rolling(5, min_periods=5).mean()
    ma20 = close.rolling(20, min_periods=20).mean()
    ma60 = close.rolling(60, min_periods=60).mean()
    avgamt20 = amount.rolling(20, min_periods=20).mean()
    ret5 = close / close.shift(5) - 1
    ret20 = close / close.shift(20) - 1
    low60 = low.rolling(60, min_periods=60).min()
    eligible = close.notna() & (amount >= 20000) & (close >= 2) & close.shift(60).notna()
    n = len(dates)
    start = next((i for i, d in enumerate(dates) if d >= START), n)
    rows = []
    for i in range(start, n - horizon - 2, freq):
        if name == "crash_rs":
            if not (market_ret.iloc[i] < -0.015):
                continue
        cond = cond_fn(i, close, open_, low, pct, amount, ma5, ma20, ma60, avgamt20, ret5, ret20, low60, eligible)
        score = score_fn(i, close, pct, amount, ma5, ma20, ret5, ret20, low60)
        cand = cond.fillna(False) & eligible.iloc[i] & score.notna()
        if int(cand.sum()) < 5:
            continue
        codes = score[cand].nlargest(TOPN).index
        entry = open_.iloc[i + 1][codes]
        exit_ = close.iloc[i + horizon][codes]
        prev_close = close.iloc[i][codes]
        ok = entry.notna() & exit_.notna() & (entry > 0) & ((entry / prev_close - 1) <= 0.095)
        if int(ok.sum()) < 5:
            continue
        ret = (exit_[ok] / entry[ok] - 1 - COST).astype(float)
        ret = ret[(ret > -0.5) & (ret < 0.5)]
        if len(ret) < 5:
            continue
        universe = eligible.iloc[i]
        b_entry = open_.iloc[i + 1][universe]
        b_exit = close.iloc[i + horizon][universe]
        b_prev = close.iloc[i][universe]
        bok = b_entry.notna() & b_exit.notna() & (b_entry > 0) & ((b_entry / b_prev - 1) <= 0.095)
        bret = (b_exit[bok] / b_entry[bok] - 1 - COST).astype(float)
        bret = bret[(bret > -0.5) & (bret < 0.5)]
        if len(bret) < 10:
            continue
        rows.append({"date": dates[i], "n": int(len(ret)), "ret": float(ret.mean()),
                     "bench": float(bret.mean()), "excess": float(ret.mean() - bret.mean())})
    df = pd.DataFrame(rows)
    if df.empty:
        return {"name": name, "n_periods": 0}
    t, p = newey_west_t(df["excess"].values, horizon)
    ann = float(df["excess"].mean() * 252 / freq)
    split = {}
    for label, sub in (("full", df), ("is_2022_2024", df[df["date"] <= "20241231"]),
                       ("oos_2025_2026", df[df["date"] >= "20250101"])):
        if len(sub) >= 5:
            tt, pp = newey_west_t(sub["excess"].values, horizon)
            split[label] = {"periods": int(len(sub)), "mean_excess_pct": round(float(sub["excess"].mean()) * 100, 3),
                            "t": round(tt, 3), "p": round(pp, 4),
                            "ann_excess_pct": round(float(sub["excess"].mean() * 252 / freq) * 100, 2),
                            "hit": round(float((sub["excess"] > 0).mean()) * 100, 1)}
    return {"name": name, "n_periods": int(len(df)), "avg_names": round(float(df["n"].mean()), 1),
            "mean_excess_pct": round(float(df["excess"].mean()) * 100, 3),
            "mean_ret_pct": round(float(df["ret"].mean()) * 100, 3),
            "mean_bench_pct": round(float(df["bench"].mean()) * 100, 3),
            "ann_excess_pct": round(ann * 100, 2),
            "ann_ret_pct": round(float(df["ret"].mean() * 252 / freq) * 100, 2),
            "ann_bench_pct": round(float(df["bench"].mean() * 252 / freq) * 100, 2),
            "t": round(t, 3), "p": round(p, 4),
            "hit": round(float((df["excess"] > 0).mean()) * 100, 1), "split": split,
            "periods": df.to_dict("records")}


def main():
    p = load_panel()
    m = matrices(p)
    dates = list(m["close"].index)
    pct = m["pct_chg"]
    market_ret = pct.mean(axis=1) / 100
    out = {"source": "https://www.xueqiu.com/4447395328/234638854", "published": "2022-11-06",
           "start": START, "cost_roundtrip": COST, "topn": TOPN,
           "note": "测试的是我们对公开规则的formalization，不是UP主真实账户；发布后数据，仍有解释/样本偏差",
           "strategies": []}

    def cross_up(s, ma):
        return (s > ma) & (s.shift(1) <= ma.shift(1))

    def c_ma5(i, close, open_, low, pct, amount, ma5, ma20, ma60, aa, r5, r20, l60, elig):
        return cross_up(close, ma5).iloc[i] & (close.iloc[i] > ma20.iloc[i])

    def c_ma20(i, close, open_, low, pct, amount, ma5, ma20, ma60, aa, r5, r20, l60, elig):
        return cross_up(close, ma20).iloc[i]

    def c_pull(i, close, open_, low, pct, amount, ma5, ma20, ma60, aa, r5, r20, l60, elig):
        return ((close.iloc[i] > ma20.iloc[i]) & ((close.iloc[i] / ma5.iloc[i] - 1).abs() < 0.03)
                & (amount.iloc[i] < 0.8 * aa.iloc[i]) & (pct.iloc[i] < 3))

    def c_leader(i, close, open_, low, pct, amount, ma5, ma20, ma60, aa, r5, r20, l60, elig):
        return ((close.iloc[i] > ma20.iloc[i]) & pct.iloc[i].between(0, 7) & (amount.iloc[i] > 50000))

    def c_low(i, close, open_, low, pct, amount, ma5, ma20, ma60, aa, r5, r20, l60, elig):
        return ((close.iloc[i] <= l60.iloc[i] * 1.10) & (close.iloc[i] > ma5.iloc[i]) & (pct.iloc[i] < 3))

    def c_nochase(i, close, open_, low, pct, amount, ma5, ma20, ma60, aa, r5, r20, l60, elig):
        return ((close.iloc[i] > ma20.iloc[i]) & pct.iloc[i].between(0, 5) & (r5.iloc[i] > 0))

    def s_rs(i, close, pct, amount, ma5, ma20, r5, r20, l60):
        return r5.iloc[i]

    configs = [
        ("R1_crash_rs", c_leader if False else (lambda i, *a: pd.Series(True, index=close.index)), s_rs, 5, 5),
        ("R2_ma5_reclaim", c_ma5, s_rs, 5, 5),
        ("R3_ma20_reclaim", c_ma20, s_rs, 10, 10),
        ("R4_volume_pullback", c_pull, s_rs, 5, 5),
        ("R8_theme_leader", c_leader, s_rs, 5, 5),
        ("R10_no_chase", c_nochase, lambda i, close, pct, amount, ma5, ma20, r5, r20, l60: r5.iloc[i], 3, 3),
    ]
    # R1 uses all stocks on crash days, score = 5d relative strength
    configs[0] = ("R1_crash_rs", lambda i, *a: pd.Series(True, index=m["close"].columns), s_rs, 5, 5)
    close = m["close"]
    for name, cond, score, h, f in configs:
        print("running", name, flush=True)
        out["strategies"].append(run_signal(name, cond, score, h, f, m, dates, market_ret))
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "results.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in out.items() if k != "strategies"}, ensure_ascii=False, indent=2))
    for s in out["strategies"]:
        print(s.get("name"), {k: s.get(k) for k in ("n_periods", "avg_names", "mean_excess_pct", "ann_excess_pct", "t", "p", "hit")}, s.get("split"))


if __name__ == "__main__":
    main()
