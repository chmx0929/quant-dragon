#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Factor diagnostics for the Tushare 37-factor monthly panel.

Outputs: coverage.json, correlation.json, backtest.json, complementarity.json.
Research only. No production changes.
"""
from __future__ import annotations

import json
import math
import pickle
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
CACHE = ROOT / "data" / "backtest" / "cache"
OUT = Path(__file__).resolve().parent
MAIN = ("600", "601", "603", "605", "000", "001", "002", "003")
COST = 0.002
TOP_Q = 0.20
MIN_NAMES = 30


def load():
    ts = pickle.loads((CACHE / "ts_factor_panel_20221201_20261031.pkl").read_bytes())
    stk = pickle.loads((CACHE / "stk_factor_panel.pkl").read_bytes())
    mkt = pickle.loads((CACHE / "marketx_20220104_20261113.pkl").read_bytes())
    return ts, stk, mkt


def main_codes(codes):
    return [c for c in codes if str(c)[:3] in MAIN]


def metrics(x):
    x = np.asarray(x, dtype=float)
    x = x[np.isfinite(x)]
    n = len(x)
    if n == 0:
        return {"n": 0}
    cum = float(np.prod(1 + x) - 1)
    ann = (1 + cum) ** (12 / n) - 1 if n else float("nan")
    vol = float(np.std(x, ddof=1) * math.sqrt(12)) if n > 1 else float("nan")
    sd = float(np.std(x, ddof=1)) if n > 1 else 0.0
    sharpe = float(np.mean(x) / sd * math.sqrt(12)) if n > 1 and sd > 0 else float("nan")
    eq = np.cumprod(1 + x)
    mdd = float(np.min(eq / np.maximum.accumulate(eq) - 1))
    t = float(np.mean(x) / (sd / math.sqrt(n))) if n > 1 and sd > 0 else float("nan")
    return {"n": n, "cum_pct": round(cum * 100, 2), "ann_pct": round(ann * 100, 2),
            "vol_pct": round(vol * 100, 2) if np.isfinite(vol) else None,
            "sharpe": round(sharpe, 3) if np.isfinite(sharpe) else None,
            "mdd_pct": round(mdd * 100, 2), "t": round(t, 3) if np.isfinite(t) else None,
            "hit_pct": round(float((x > 0).mean()) * 100, 1)}


def monthly_rows(ts, mkt, dates, start="20240101"):
    """Build per-date cross-section: factor values, next-month return, eligibility."""
    codes = main_codes(ts["codes"])
    cidx = {c: j for j, c in enumerate(ts["codes"])}
    out = []
    for i in range(len(dates) - 1):
        d0, d1 = dates[i], dates[i + 1]
        if d0 < start:
            continue
        m0 = mkt.get(d0) or {}
        m1 = mkt.get(d1) or {}
        rows = []
        for c in codes:
            q0 = m0.get(c)
            q1 = m1.get(c)
            if not q0 or not q1:
                continue
            try:
                close0 = float(q0["close"]); close1 = float(q1["close"]); amount = float(q0.get("amount") or 0)
            except (TypeError, ValueError, KeyError):
                continue
            if close0 < 2 or amount < 20000 or close1 <= 0:
                continue
            ret = close1 / close0 - 1
            if not np.isfinite(ret) or abs(ret) > 1.0:
                continue
            rows.append({"code": c, "ret": ret, "close": close0, "amount": amount,
                         "j": cidx.get(c)})
        if len(rows) < 100:
            continue
        df = pd.DataFrame(rows)
        df["date"] = d0
        out.append((i, d0, d1, df))
    return out


def coverage(ts, dates, rows):
    codes = ts["codes"]
    facs = ts["factors"]
    main = np.array([str(c)[:3] in MAIN for c in codes])
    mat = ts["mat"][:, main, :]
    mcodes = [c for c, m in zip(codes, main) if m]
    out = {"n_dates": len(dates), "n_codes": int(main.sum()), "factors": {}}
    for k, f in enumerate(facs):
        per = []
        for i, d in enumerate(dates):
            v = mat[i, :, k]
            fin = np.isfinite(v)
            anyf = np.isfinite(ts["mat"][i, main, :]).any(axis=1)
            denom = int(anyf.sum()) or len(v)
            per.append(float(fin.sum() / denom) if denom else 0.0)
        out["factors"][f] = {"mean_coverage": round(float(np.mean(per)) * 100, 2),
                             "min_coverage": round(float(np.min(per)) * 100, 2),
                             "dates_lt_50": int(np.sum(np.array(per) < 0.5))}
    return out


def correlations(ts, dates, rows):
    facs = ts["factors"]
    mats = []
    for i, d, d1, df in rows:
        sub = ts["mat"][i][[ts["codes"].index(c) for c in df["code"]]]
        s = pd.DataFrame(sub, index=df["code"].values, columns=facs)
        if len(s) < MIN_NAMES:
            continue
        r = s.rank(pct=True)
        c = r.corr(method="spearman", min_periods=MIN_NAMES)
        mats.append(c.values.astype(float))
    arr = np.nanmean(np.stack(mats), axis=0) if mats else np.full((len(facs), len(facs)), np.nan)
    out = {"n_dates": len(mats), "mean_abs_corr": round(float(np.nanmean(np.abs(arr[np.triu_indices_from(arr, 1)]))) , 3),
           "max_abs_corr": round(float(np.nanmax(np.abs(arr[np.triu_indices_from(arr, 1)]))), 3),
           "condition_number": None, "pairs": [], "eigenvalues": []}
    try:
        ev = np.linalg.eigvalsh(arr)
        out["eigenvalues"] = [round(float(x), 3) for x in ev[::-1]]
        out["condition_number"] = round(float(ev[-1] / max(ev[0], 1e-12)), 1)
        out["pc80"] = int(np.searchsorted(np.cumsum(ev[::-1]) / ev.sum(), 0.8) + 1)
    except np.linalg.LinAlgError:
        pass
    pairs = []
    for a in range(len(facs)):
        for b in range(a + 1, len(facs)):
            if np.isfinite(arr[a, b]):
                pairs.append((abs(float(arr[a, b])), facs[a], facs[b], float(arr[a, b])))
    pairs.sort(reverse=True)
    out["pairs"] = [{"a": a, "b": b, "corr": round(c, 3)} for _, a, b, c in pairs[:15]]
    out["matrix"] = [[round(float(x), 3) if np.isfinite(x) else None for x in row] for row in arr]
    out["factor_order"] = facs
    return out


def backtest(ts, dates, rows):
    facs = ts["factors"]
    per = {f: [] for f in facs}
    for i, d, d1, df in rows:
        if len(df) < MIN_NAMES:
            continue
        sub = ts["mat"][i][[ts["codes"].index(c) for c in df["code"]]]
        s = pd.DataFrame(sub, index=df["code"].values, columns=facs)
        ret = df.set_index("code")["ret"]
        for f in facs:
            v = s[f]
            ok = v.notna() & ret.notna()
            if int(ok.sum()) < MIN_NAMES:
                continue
            vv = v[ok].rank(pct=True)
            rr = ret[ok]
            n = len(vv); k = max(MIN_NAMES, int(n * TOP_Q))
            top = vv.nlargest(k).index
            bot = vv.nsmallest(k).index
            top_ret = float(rr.loc[top].mean() - COST)
            bot_ret = float(rr.loc[bot].mean() + COST)  # short rebate/cost simplified
            uni = float(rr.mean())
            ic = float(pd.Series(vv.values).corr(pd.Series(rr.values), method="spearman")) if n > 2 else np.nan
            q = pd.qcut(vv.rank(method="first"), 5, labels=False)
            qm = rr.groupby(q.values).mean()
            qrow = {f"q{int(i)+1}": float(qm.get(i, np.nan)) for i in range(5)}
            per[f].append({"date": d, "n": n, "top": top_ret, "bottom": bot_ret,
                           "ls": top_ret - bot_ret, "long_excess": top_ret - uni,
                           "universe": uni, "ic": ic, **qrow})
    out = []
    for f in facs:
        r = pd.DataFrame(per[f])
        if r.empty:
            continue
        ic = r["ic"].dropna()
        m = metrics(r["ls"].values)
        ml = metrics(r["long_excess"].values)
        ic_t = float(ic.mean() / (ic.std(ddof=1) / math.sqrt(len(ic)))) if len(ic) > 1 and ic.std(ddof=1) > 0 else np.nan
        qraw = [float(r[f"q{i}"].mean()) for i in range(1, 6)]
        mono = float(pd.Series(range(5)).corr(pd.Series(qraw), method="spearman"))
        out.append({"factor": f, "periods": int(len(r)), "avg_names": round(float(r["n"].mean()), 1),
                    "quintiles_pct": [round(x * 100, 3) for x in qraw],
                    "q_monotonicity": round(mono, 3),
                    "ic_mean": round(float(ic.mean()), 4), "ic_std": round(float(ic.std(ddof=1)), 4),
                    "icir": round(float(ic.mean() / ic.std(ddof=1)), 3) if ic.std(ddof=1) else None,
                    "ic_t": round(ic_t, 2) if np.isfinite(ic_t) else None,
                    "ls": m, "long_excess": ml,
                    "avg_top_pct": round(float(r["top"].mean()) * 100, 2),
                    "avg_bottom_pct": round(float(r["bottom"].mean()) * 100, 2),
                    "avg_universe_pct": round(float(r["universe"].mean()) * 100, 2),
                    "series": r[["date", "top", "bottom", "ls", "long_excess", "ic", "n"]].to_dict("records")})
    # Benjamini-Hochberg q across factors on LS mean t
    valid = [x for x in out if x["ls"].get("t") is not None]
    p = []
    for x in valid:
        t = x["ls"]["t"]
        p.append(math.erfc(abs(t) / math.sqrt(2)))
    order = np.argsort(p)
    q = [None] * len(p)
    for rank, idx in enumerate(order, 1):
        q[idx] = min(1.0, p[idx] * len(p) / rank)
    for x, qq in zip(valid, q):
        x["ls_q"] = round(float(qq), 4)
    ic_valid = [x for x in out if x.get("ic_t") is not None]
    ic_p = [math.erfc(abs(x["ic_t"]) / math.sqrt(2)) for x in ic_valid]
    ic_order = np.argsort(ic_p)
    ic_q = [None] * len(ic_p)
    for rank, idx in enumerate(ic_order, 1):
        ic_q[idx] = min(1.0, ic_p[idx] * len(ic_p) / rank)
    for x, qq in zip(ic_valid, ic_q):
        x["ic_q"] = round(float(qq), 4)
    out.sort(key=lambda x: -(x["ls"].get("t") or -99))
    return {"periods": [rows[0][1], rows[-1][1]] if rows else [], "factors": out}


def complementarity(ts, stk, rows):
    sdates = [str(x) for x in stk["dates"]]
    scodes = [str(x) for x in stk["codes"]]
    scidx = {c: j for j, c in enumerate(scodes)}
    ts_codes = ts["codes"]
    tcidx = {c: j for j, c in enumerate(ts_codes)}
    cols = stk["cols"]
    out = {"n_dates": 0, "factors": {}, "columns": len(cols), "note": "rank correlation / technical PC residual IC"}
    per_factor = {f: [] for f in ts["factors"]}
    for i, d, d1, df in rows:
        if d not in sdates:
            continue
        si = sdates.index(d)
        common = [c for c in df["code"] if c in scidx and c in tcidx]
        if len(common) < MIN_NAMES:
            continue
        ti = [tcidx[c] for c in common]; sj = [scidx[c] for c in common]
        tech = stk["mat"][si][sj, :].astype(float)
        ret = df.set_index("code").loc[common, "ret"].values
        tmat = ts["mat"][i][ti, :].astype(float)
        # rank tech columns; choose usable
        tdf = pd.DataFrame(tech, columns=cols)
        ranks = tdf.rank(pct=True)
        coverage_cols = ranks.notna().mean()
        use = [c for c in cols if coverage_cols[c] >= 0.6]
        if len(use) < 5:
            continue
        X = ranks[use].fillna(0.5).values
        # PCA on standardized ranks
        X = (X - X.mean(0)) / np.where(X.std(0) > 0, X.std(0), 1)
        try:
            u, s, vt = np.linalg.svd(X, full_matrices=False)
            pcs = u[:, :5] * s[:5]
        except np.linalg.LinAlgError:
            continue
        fdf = pd.DataFrame(tmat, columns=ts["factors"], index=common)
        for f in ts["factors"]:
            fv = fdf[f].values.astype(float)
            ok = np.isfinite(fv) & np.isfinite(ret)
            if int(ok.sum()) < MIN_NAMES:
                continue
            fr = pd.Series(fv[ok]).rank(pct=True).values
            tr = ret[ok]
            # max correlation with any technical column
            cors = []
            for c in use:
                x = ranks[c].values[ok]
                m = np.isfinite(x) & np.isfinite(fr)
                if m.sum() >= MIN_NAMES and np.std(x[m]) > 0 and np.std(fr[m]) > 0:
                    cors.append(abs(float(np.corrcoef(x[m], fr[m])[0, 1])))
            # residual IC after 5 PCs
            Xp = np.column_stack([np.ones(ok.sum()), pcs[ok, :5]])
            beta, *_ = np.linalg.lstsq(Xp, fr, rcond=None)
            resid = fr - Xp @ beta
            ic_raw = float(pd.Series(fr).corr(pd.Series(tr), method="spearman"))
            ic_res = float(pd.Series(resid).corr(pd.Series(tr), method="spearman"))
            r2 = 1 - float(np.var(resid) / max(np.var(fr), 1e-12))
            per_factor[f].append({"date": d, "n": int(ok.sum()), "max_corr": max(cors) if cors else 0.0,
                                  "r2": r2, "ic_raw": ic_raw, "ic_resid": ic_res})
    for f, vals in per_factor.items():
        if not vals:
            continue
        v = pd.DataFrame(vals)
        out["factors"][f] = {"dates": int(len(v)), "avg_n": round(float(v["n"].mean()), 1),
                             "max_abs_corr": round(float(v["max_corr"].mean()), 3),
                             "tech_r2": round(float(v["r2"].mean()), 3),
                             "ic_raw": round(float(v["ic_raw"].mean()), 4),
                             "ic_resid": round(float(v["ic_resid"].mean()), 4),
                             "ic_retained_pct": round(float(v["ic_resid"].mean() / v["ic_raw"].mean() * 100), 1) if v["ic_raw"].mean() else None}
    out["n_dates"] = max([x["dates"] for x in out["factors"].values()] or [0])
    return out


def main():
    ts, stk, mkt = load()
    dates = [str(x) for x in ts["dates"]]
    rows = monthly_rows(ts, mkt, dates)
    print("monthly cross-sections", len(rows), "dates", rows[0][1] if rows else None, rows[-1][2] if rows else None, flush=True)
    cov = coverage(ts, dates, rows)
    cor = correlations(ts, dates, rows)
    bt = backtest(ts, dates, rows)
    comp = complementarity(ts, stk, rows)
    OUT.mkdir(parents=True, exist_ok=True)
    for name, obj in (("coverage.json", cov), ("correlation.json", cor),
                      ("backtest.json", bt), ("complementarity.json", comp)):
        (OUT / name).write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"coverage_factors": len(cov["factors"]), "corr_dates": cor["n_dates"],
                      "bt_factors": len(bt["factors"]), "bt_periods": bt["periods"],
                      "comp_factors": len(comp["factors"])}, ensure_ascii=False, indent=2))
    print("TOP LS")
    for x in bt["factors"][:10]:
        print(x["factor"], x["ic_mean"], x["ls"].get("ann_pct"), x["ls"].get("sharpe"), x["ls"].get("t"), x.get("ls_q"))
    print("TOP CORR PAIRS", cor["pairs"][:8])


if __name__ == "__main__":
    main()
