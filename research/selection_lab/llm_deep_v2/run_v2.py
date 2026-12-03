#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v2 评测：深度排序分（3~5 seed 集成）+ LLM 规则 → 每日 Top1 / 1 仓 / 无止损。

口径与生产/基线完全一致：short_horizon.simulate + 相对上证胜率
（trade 收益 > 同一持有期上证开盘收益）。三折 walk-forward。
先做「快速代理筛选」（用面板标签直接算胜率），再对入围配置跑真实 simulate。
"""
from __future__ import annotations

import argparse
import json
import pickle
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(r"E:/quant-dragon")
V2 = ROOT / "research/selection_lab/llm_deep_v2"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "research/selection_lab/llm_deep"))
sys.path.insert(0, str(V2))
import eval_lib as E  # noqa: E402
import llm_rules_v2 as LR  # noqa: E402

PANEL = ROOT / "research/selection_lab/llm_deep/panel.pkl"
CAND = V2 / "cand_v2.pkl"
PRED_FILES = [V2 / "deep_preds_recent.pkl"]
DAYGATE = V2 / "daygate_preds.pkl"
OUT = V2 / "results_v2.json"


def build_df(panel):
    days = panel["days"]; cd = panel["cand_day"]; cc = panel["cand_code"]
    df = pd.DataFrame(panel["cand"])
    df["day_idx"] = cd; df["code_idx"] = cc
    C = panel["CTX"]
    for j, nm in enumerate(panel["CTX_names"]):
        df["d_" + nm] = C[cd, j]
    df["idx_pct"] = df["d_idx_pct"]; df["breadth"] = df["d_breadth"]
    df["idx_ret5"] = df["d_idx_ret5"]; df["amt_ratio"] = df["d_amt_ratio"]
    df["signal_date"] = df["signal_date"].astype(str)
    df["bucket"] = df["theme"].map(LR.LR.theme_bucket)
    df["fold"] = None
    for name, tr_end, ts, te in E.FOLDS:
        df.loc[(df.signal_date >= ts) & (df.signal_date <= te), "fold"] = name
    for h in (1, 2, 3):
        df[f"ex{h}"] = panel["EX"][h][cd, cc]
    return df


def zs_per_day(df, vals, daycol="signal_date"):
    s = pd.Series(vals, index=df.index)
    g = s.groupby(df[daycol])
    mu = g.transform("mean"); sd = g.transform("std").replace(0, np.nan)
    return ((s - mu) / sd).fillna(0.0).values


def attach_preds(df, preds):
    """把每个 variant 的各折预测拼成整列；seed 集成 = 逐日 z-score 后平均。"""
    variants = sorted({k.split("|")[1] for k in preds})
    meta = {}
    for var in variants:
        for h in (1, 2, 3):
            df[f"r{h}_{var}"] = np.nan; df[f"p{h}_{var}"] = np.nan
            df[f"rsd{h}_{var}"] = np.nan
        meta[var] = {"folds": [], "n_seeds": None}
    for key, d in preds.items():
        fold, var = key.split("|")
        idx = np.asarray(d["idx"], dtype=int)
        seeds = d["seeds"]
        meta[var]["n_seeds"] = len(seeds)
        meta[var]["folds"].append({"fold": fold, "n": int(len(idx)),
                                   "n_pre_rows": d.get("n_pre_rows"), "n_ft": d["n_ft"]})
        for h in (1, 2, 3):
            S = np.stack([s["score"][:, h - 1] for s in seeds])      # (nseed, n)
            P = np.stack([s["prob"][:, h - 1] for s in seeds])
            Z = np.zeros_like(S)
            day = df.loc[idx, "signal_date"].values
            for i in range(len(seeds)):
                sub = pd.Series(S[i])
                g = sub.groupby(day)
                mu = g.transform("mean"); sd = g.transform("std").replace(0, np.nan)
                Z[i] = ((sub - mu) / sd).fillna(0.0).values
            df.loc[idx, f"r{h}_{var}"] = Z.mean(0)
            df.loc[idx, f"rsd{h}_{var}"] = Z.std(0)
            df.loc[idx, f"p{h}_{var}"] = P.mean(0)
    return df, variants, meta


def ic_diag(df, variants):
    out = {}
    from scipy.stats import spearmanr
    for var in variants:
        out[var] = {}
        for h in (1, 2, 3):
            col = f"r{h}_{var}"
            o = {}
            for name, tr_end, ts, te in E.FOLDS:
                sub = df[(df.fold == name) & df[col].notna() & df[f"ex{h}"].notna()]
                ics = []
                for day, g in sub.groupby("signal_date"):
                    if len(g) < 5:
                        continue
                    r = spearmanr(g[col].values, g[f"ex{h}"].values).correlation
                    if np.isfinite(r):
                        ics.append(r)
                o[name] = round(float(np.mean(ics)), 4) if ics else None
                o[name + "_days"] = len(ics)
            out[var][f"h{h}"] = o
    return out


def fast_proxy(df, score_col, mask, hold):
    """代理指标：直接按「当日 Top1 + 标签超额」算 n/胜率（不跑 simulate），仅用于筛选。"""
    sub = df[mask & np.isfinite(df[score_col].values)]
    if not len(sub):
        return None
    sub = sub.sort_values(score_col, ascending=False).groupby("signal_date").head(1)
    # 1 仓近似：按日顺序，等价持有期内不重复开仓（simulate 的真实约束在二阶段核验）
    sub = sub.sort_values("signal_date")
    v = sub[f"ex{hold}"].values
    ok = np.isfinite(v)
    if ok.sum() < 10:
        return None
    return {"n_proxy": int(ok.sum()), "win_proxy": round(float((v[ok] > 0).mean()) * 100, 1)}


def evaluate(df, ctx, score_col, mask, hold):
    sig = E.top1_signals(df, ctx, score_col, mask)
    if not sig:
        return None
    folds = []
    for fname, tr_end, ts, te in E.FOLDS:
        sm = {k: v for k, v in sig.items() if ts <= ctx.rows_days[k] <= te}
        r = E.run_signals(ctx, sm, hold)
        folds.append({"fold": fname, "n": r["n"], "ex_win": r["ex_win"], "cum": r["cum"],
                      "mdd": r["mdd"], "ex_mean": r["ex_mean"]})
    tot = E.run_signals(ctx, sig, hold)
    return {"n": tot["n"], "ex_win": tot["ex_win"], "ex_mean": tot["ex_mean"],
            "cum": tot["cum"], "mdd": tot["mdd"], "raw_win": tot["raw_win"],
            "signals": tot["signals"], "folds": folds}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", default="all", choices=["proxy", "sim", "all"])
    ap.add_argument("--top", type=int, default=160, help="二阶段跑真实 simulate 的配置数")
    ap.add_argument("--seeds-key", default=None)
    args = ap.parse_args()
    t0 = time.time()
    panel = pickle.loads(PANEL.read_bytes())
    preds = {}
    for p in PRED_FILES:
        if p.exists():
            preds.update(pickle.loads(p.read_bytes()))
    print(f"[eval] preds keys: {list(preds)}", flush=True)
    daygate = pickle.loads(DAYGATE.read_bytes()) if DAYGATE.exists() else {}
    # 把学习型日级闸门注册成 gate（按折/日期映射，只用 T 日可知特征训练）
    for h in (1, 2, 3):
        for lo in (0.50, 0.55):
            def _mk(hh, thr):
                def _fn(d):
                    p = np.full(len(d), np.nan)
                    for fname, r in daygate.items():
                        mp = dict(zip(r["days"], r[f"p{hh}"]))
                        m = d.signal_date.isin(mp)
                        p[m.values] = d.loc[m, "signal_date"].map(mp).values
                    return p >= thr
                return _fn
            LR.ALL_GATES[f"gate_ml_h{h}_{lo}"] = {"desc": f"学习型日闸门 h{h} p>={lo}",
                                                 "why": "walk-forward 训练（只用训练期候选池平均超额标签）",
                                                 "fn": _mk(h, lo)}
    df = build_df(panel)
    df, variants, meta = attach_preds(df, preds)
    print(f"[eval] cand={len(df)} variants={variants} df build {time.time()-t0:.0f}s", flush=True)
    ic = ic_diag(df, variants)
    print("[eval] IC:", json.dumps(ic, ensure_ascii=False), flush=True)

    # ---- 配置网格 ----
    gates = ["gate_all", "gate_baseline", "gate_loose", "gate_looser", "gate_no_overext",
             "gate_breadth_only", "gate_v2_primary", "gate_v2_trend", "gate_v2_vol",
             "gate_v2_noext", "gate_v2_wide"]
    gates += [g for g in LR.ALL_GATES if g.startswith("gate_ml_")]
    filters = ["f_all", "f_combo_llm", "f_atr_lt7", "f_no_zombie", "f_heat_le4",
               "f_v2_noext", "f_v2_liquid", "f_v2_lowvol", "f_v2_core", "f_v2_vol"]
    proxies = []
    gate_cache = {g: np.asarray(LR.ALL_GATES[g]["fn"](df), bool) for g in gates}
    filt_cache = {f: np.asarray(LR.ALL_FILTERS[f]["fn"](df), bool) for f in filters}
    types = {"r": [-0.2, 0.0, 0.2], "p": [0.5, 0.55, 0.6], "b": [-0.2, 0.0, 0.2]}
    for var in variants:
        for h in (1, 2, 3):
            df[f"b{h}_{var}"] = 0.5 * df[f"r{h}_{var}"] + 0.5 * (2 * df[f"p{h}_{var}"] - 1)
            cols = {"r": f"r{h}_{var}", "p": f"p{h}_{var}", "b": f"b{h}_{var}"}
            for st, col in cols.items():
                base = np.isfinite(df[col].values)
                for g in gates:
                    gm = gate_cache[g]
                    for f in filters:
                        m = base & gm & filt_cache[f]
                        for thr in types[st]:
                            if np.sum(m & (df[col].values > thr)) < 40:
                                continue
                            pr = fast_proxy(df, col, m & (df[col].values > thr), h)
                            if pr is None or pr["n_proxy"] < 60:
                                continue
                            proxies.append({"variant": var, "hold": h, "stype": st,
                                            "score": col, "gate": g, "filter": f, "thr": thr,
                                            **pr})
    proxies.sort(key=lambda r: (-r["win_proxy"], -r["n_proxy"]))
    print(f"[eval] proxy configs={len(proxies)} {time.time()-t0:.0f}s", flush=True)
    (V2 / "proxy_v2.json").write_text(json.dumps(proxies[:600], ensure_ascii=False, indent=1),
                                     encoding="utf-8")

    # ---- 二阶段：真实 simulate ----
    ctx = E.Ctx()
    chosen = []
    seen = set()
    # 预注册：LLM 先验主配置（不看 OOS 结果，先定）
    pre = []
    for var in variants:
        for h in (2, 3):
            pre.append({"variant": var, "hold": h, "stype": "r", "gate": LR.PRIMARY_GATE,
                        "filter": LR.PRIMARY_FILTER, "thr": 0.0})
            pre.append({"variant": var, "hold": h, "stype": "b", "gate": "gate_v2_trend",
                        "filter": "f_v2_core", "thr": 0.0})
    for c in pre:
        key = (c["variant"], c["hold"], c["stype"], c["gate"], c["filter"], c["thr"])
        if key not in seen:
            seen.add(key); chosen.append(c)
    for c in proxies[:args.top]:
        key = (c["variant"], c["hold"], c["stype"], c["gate"], c["filter"], c["thr"])
        if key not in seen:
            seen.add(key); chosen.append(c)
    print(f"[eval] simulate configs={len(chosen)}", flush=True)
    results = []
    for i, c in enumerate(chosen):
        if "score" not in c:
            c["score"] = (f"r{c['hold']}_{c['variant']}" if c["stype"] == "r"
                          else (f"p{c['hold']}_{c['variant']}" if c["stype"] == "p"
                                else f"b{c['hold']}_{c['variant']}"))
        col = c["score"]
        m = (np.isfinite(df[col].values) & gate_cache[c["gate"]] & filt_cache[c["filter"]]
             & (df[col].values > c["thr"]))
        r = evaluate(df, ctx, col, m, c["hold"])
        if r:
            results.append({**c, **r})
        if (i + 1) % 25 == 0:
            print(f"[eval] sim {i+1}/{len(chosen)} {time.time()-t0:.0f}s", flush=True)
    results.sort(key=lambda r: (-(r["ex_win"] or 0), -(r["n"] or 0)))
    elig = [r for r in results if r["n"] >= 80 and r["ex_win"] is not None]
    out = {"baseline": {"ex_win": 61.3, "n": 80, "cum": 68.33,
                        "note": "LGBM h1+score>0+idx>0.5+breadth>0.55, hold1（v1 复现）"},
           "bar": "n>=80 且 相对上证胜率 > 61.3%", "ic": ic, "variants": meta,
           "n_proxy": len(proxies), "n_sim": len(results),
           "eligible_n_ge_80": elig[:40], "all": results,
           "primary_preregistered": [r for r in results
                                     if r["gate"] == LR.PRIMARY_GATE
                                     and r["filter"] == LR.PRIMARY_FILTER]}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2, default=float), encoding="utf-8")
    print(f"[eval] done {time.time()-t0:.0f}s n={len(results)} eligible={len(elig)}", flush=True)
    for r in elig[:12]:
        print(f"  {r['variant']} h{r['hold']} {r['stype']} {r['gate']} {r['filter']} "
              f"thr{r['thr']} n={r['n']} win={r['ex_win']} cum={r['cum']} mdd={r['mdd']}", flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
