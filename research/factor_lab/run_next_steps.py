#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Next-step checks: size-neutral, factor clustering, walk-forward composite."""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_factor_diagnostics as FD  # noqa: E402

OUT = Path(__file__).resolve().parent
TOPK = (5, 10)
COST = 0.002
TOP_Q = 0.20
MIN_NAMES = 30


def rank(s):
    return pd.Series(s).rank(pct=True)


def portfolio_from_score(score, ret, i):
    ok = score.notna() & ret.notna()
    if int(ok.sum()) < MIN_NAMES:
        return None
    s = score[ok].astype(float)
    r = ret[ok]
    v = s.rank(pct=True)
    k = max(MIN_NAMES, int(len(v) * TOP_Q))
    top = v.nlargest(k).index
    bot = v.nsmallest(k).index
    top_ret = float(r.loc[top].mean() - COST)
    bot_ret = float(r.loc[bot].mean() + COST)
    return {"date": i, "n": int(len(v)), "top": top_ret, "bottom": bot_ret,
            "ls": top_ret - bot_ret, "long_excess": top_ret - float(r.mean())}


def build(ts, rows):
    facs = ts["factors"]
    tcidx = {c: j for j, c in enumerate(ts["codes"])}
    data = []
    for i, d, d1, df in rows:
        sub = ts["mat"][i][[tcidx[c] for c in df["code"]]]
        fdf = pd.DataFrame(sub, index=df["code"].values, columns=facs)
        data.append((i, d, df.set_index("code")["ret"], fdf))
    return data


def size_neutral(data, facs):
    out = {}
    for f in facs:
        if f in ("size", "float_size"):
            continue
        rows = []
        for i, d, ret, fdf in data:
            if "size" not in fdf:
                continue
            x = fdf[f].astype(float)
            s = fdf["size"].astype(float)
            ok = x.notna() & s.notna() & ret.notna()
            if int(ok.sum()) < MIN_NAMES:
                continue
            xr = rank(x[ok].values); sr = rank(s[ok].values)
            X = np.column_stack([np.ones(len(sr)), sr.values])
            beta, *_ = np.linalg.lstsq(X, xr.values, rcond=None)
            resid = xr.values - X @ beta
            sc = pd.Series(resid, index=x.index[ok])
            p = portfolio_from_score(sc, ret[ok], d)
            if p:
                p["ic"] = float(pd.Series(resid).corr(pd.Series(ret[ok].values), method="spearman"))
                rows.append(p)
        if len(rows) < 5:
            continue
        r = pd.DataFrame(rows)
        ic = r["ic"].dropna()
        m = FD.metrics(r["ls"].values)
        ml = FD.metrics(r["long_excess"].values)
        out[f] = {"periods": int(len(r)), "ic": round(float(ic.mean()), 4),
                  "ls": m, "long": ml}
    return out


def early_factor(data, facs):
    out = {}
    for f in ("MACD", "fcf_to_market"):
        rows = []
        for i, d, ret, fdf in data:
            if d >= "20240101":
                break
            sc = fdf[f].astype(float)
            p = portfolio_from_score(sc, ret, d)
            if p:
                p["ic"] = float(sc.rank().corr(ret.rank(), method="spearman")) if sc.notna().sum() > 2 else np.nan
                rows.append(p)
        if rows:
            r = pd.DataFrame(rows)
            out[f] = {"periods": int(len(r)), "ic": round(float(r["ic"].mean()), 4),
                      "ls": FD.metrics(r["ls"].values), "long": FD.metrics(r["long_excess"].values)}
    return out


def clusters(ts, data):
    corr = json.loads((OUT / "correlation.json").read_text(encoding="utf-8"))
    mat = np.array([[x if x is not None else 0 for x in row] for row in corr["matrix"]])
    facs = corr["factor_order"]
    parent = list(range(len(facs)))
    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]; a = parent[a]
        return a
    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb: parent[rb] = ra
    for a in range(len(facs)):
        for b in range(a + 1, len(facs)):
            if abs(mat[a, b]) >= 0.8:
                union(a, b)
    groups = {}
    for i, f in enumerate(facs):
        groups.setdefault(find(i), []).append(f)
    # development IC for representative choice
    dev = {}
    for f in facs:
        ics = []
        for i, d, ret, fdf in data:
            if d >= "20240101": break
            x = fdf[f].astype(float)
            ok = x.notna() & ret.notna()
            if int(ok.sum()) >= MIN_NAMES:
                ics.append(float(x[ok].rank().corr(ret[ok].rank(), method="spearman")))
        dev[f] = float(np.mean(ics)) if ics else 0.0
    out = []
    for g in groups.values():
        rep = max(g, key=lambda f: abs(dev.get(f, 0)))
        out.append({"members": sorted(g), "representative": rep,
                    "dev_ic": {f: round(dev.get(f, 0), 4) for f in sorted(g)}})
    out.sort(key=lambda x: -len(x["members"]))
    return out


def walkforward(data, facs, k):
    rows = []
    for j in range(1, len(data)):
        i, d, ret, fdf = data[j]
        if d < "20240101":
            continue
        prior = data[:j]
        means = {}
        for f in facs:
            ics = []
            for _, _, pret, pfdf in prior:
                x = pfdf[f].astype(float)
                ok = x.notna() & pret.notna()
                if int(ok.sum()) >= MIN_NAMES:
                    ics.append(float(x[ok].rank().corr(pret[ok].rank(), method="spearman")))
            if len(ics) >= 6:
                means[f] = float(np.mean(ics))
        if len(means) < 3:
            continue
        sel = sorted(means, key=lambda f: abs(means[f]), reverse=True)[:k]
        sel = [f for f in sel if abs(means[f]) >= 0.005]
        if len(sel) < 2:
            continue
        score = None
        for f in sel:
            r = fdf[f].astype(float).rank(pct=True)
            r = r.fillna(0.5) * (1 if means[f] >= 0 else -1)
            score = r if score is None else score + r
        p = portfolio_from_score(score / len(sel), ret, d)
        if p:
            p["k"] = k; p["selected"] = sel
            p["ic"] = float((score / len(sel)).corr(ret, method="spearman"))
            rows.append(p)
    if not rows:
        return {}
    r = pd.DataFrame(rows)
    return {"k": k, "periods": int(len(r)), "avg_selected": round(float(r["selected"].apply(len).mean()), 1),
            "ic": round(float(r["ic"].mean()), 4), "ls": FD.metrics(r["ls"].values),
            "long": FD.metrics(r["long_excess"].values)}


def main():
    ts, stk, mkt = FD.load()
    dates = [str(x) for x in ts["dates"]]
    rows = FD.monthly_rows(ts, mkt, dates, start="20221201")
    data = build(ts, rows)
    print("rows", len(data), data[0][1], data[-1][1], flush=True)
    out = {"rows": len(data), "first": data[0][1], "last": data[-1][1],
           "size_neutral": size_neutral(data, ts["factors"]),
           "early": early_factor(data, ts["factors"]),
           "clusters": clusters(ts, data),
           "walkforward": [walkforward(data, ts["factors"], k) for k in TOPK]}
    (OUT / "next_steps.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: out[k] for k in ("rows", "first", "last")}, ensure_ascii=False))
    print("SIZE NEUTRAL")
    for f, v in sorted(out["size_neutral"].items(), key=lambda kv: -(kv[1]["ls"].get("t") or -99))[:8]:
        print(f, v["ic"], v["ls"].get("ann_pct"), v["ls"].get("t"), v["long"].get("ann_pct"), v["long"].get("t"))
    print("EARLY", json.dumps(out["early"], ensure_ascii=False))
    print("CLUSTERS", json.dumps(out["clusters"], ensure_ascii=False)[:2500])
    print("WF", json.dumps(out["walkforward"], ensure_ascii=False)[:2500])


if __name__ == "__main__":
    main()
