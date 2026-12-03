#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""llm_deep_regime 共享库：候选帧、PIT 严格折掩码、regime 划分、生产口径回测、rankIC。

只读复用 llm_deep/ 下的 eval_lib（生产口径 1 仓短线回测）与 llm_rules（DeepSeek-V4.1-Flash
生成的 LLM 规则）。用 sys.dont_write_bytecode 保证不向 llm_deep/ 写入任何文件（含 __pycache__）。
"""
from __future__ import annotations

import hashlib
import pickle
import sys
from pathlib import Path

sys.dont_write_bytecode = True

import numpy as np
import pandas as pd

ROOT = Path(r"E:/quant-dragon")
LAB = ROOT / "research/selection_lab"
LLMD = LAB / "llm_deep"
OUTDIR = LAB / "llm_deep_regime"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(LLMD))

import eval_lib as E  # noqa: E402  只读复用（生产口径回测）
import llm_rules as LR  # noqa: E402  只读复用（LLM 规则）

OUTDIR.mkdir(parents=True, exist_ok=True)
PANEL = LLMD / "panel.pkl"
FOLDS = E.FOLDS
V5 = E.V5


def sha16(p) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()[:16]


def provenance() -> dict:
    return {
        "llm_rules_sha256_16": sha16(LLMD / "llm_rules.py"),
        "eval_lib_sha256_16": sha16(LLMD / "eval_lib.py"),
        "panel_sha256_16": sha16(PANEL),
        "note": "llm_deep/ 与生产文件只读；本目录所有产物独立。",
    }


def load_panel():
    return pickle.loads(PANEL.read_bytes())


def regime_series(panel):
    """PIT regime 标签：只用截至 T 的指数/宽度信息（trailing 250 日分位）。"""
    CTX = panel["CTX"]
    ix = {n: i for i, n in enumerate(panel["CTX_names"])}
    std_pct = CTX[:, ix["std_pct"]].astype(float)
    idx_ma20 = CTX[:, ix["idx_ma20"]].astype(float)
    breadth = CTX[:, ix["breadth"]].astype(float)
    nd = len(std_pct)
    volq = np.full(nd, np.nan)
    for i in range(nd):
        a = max(0, i - 249)
        w = std_pct[a:i + 1]
        volq[i] = float((w <= std_pct[i]).mean())
    trend = (idx_ma20 > 0).astype(int)
    volhi = (volq > 0.6).astype(int)
    risk_on = ((idx_ma20 > 0) & (breadth > 0.5)).astype(int)
    return {"volq": volq, "trend": trend, "volhi": volhi,
            "regime4": trend * 2 + volhi, "risk_on": risk_on}


def cand_frame(panel, with_regime: bool = True) -> pd.DataFrame:
    """候选帧：rows_prod 的 7443 条候选 + 面板标签/上下文 + regime 标签。"""
    days = panel["days"]
    cd = panel["cand_day"]
    cc = panel["cand_code"]
    df = pd.DataFrame(panel["cand"])
    df["day_idx"] = cd
    df["code_idx"] = cc
    df["day"] = [days[i] for i in cd]
    df["signal_date"] = df["signal_date"].astype(str)
    C = panel["CTX"]
    for j, nm in enumerate(panel["CTX_names"]):
        df["d_" + nm] = C[cd, j]
    # llm_rules 的闸门需要这几个列名（与 run_deep.build_cand 完全一致）
    df["idx_pct"] = df["d_idx_pct"]
    df["breadth"] = df["d_breadth"]
    df["idx_ret5"] = df["d_idx_ret5"]
    df["amt_ratio"] = df["d_amt_ratio"]
    for h in (1, 2, 3):
        df[f"ex{h}"] = panel["EX"][h][cd, cc]
    df["bucket"] = df["theme"].map(LR.theme_bucket)
    df["fold"] = None
    for name, tr_end, ts, te in FOLDS:
        df.loc[(df.day >= ts) & (df.day <= te), "fold"] = name
    if with_regime:
        R = regime_series(panel)
        df["volq"] = R["volq"][cd]
        df["trend"] = R["trend"][cd]
        df["volhi"] = R["volhi"][cd]
        df["regime4"] = R["regime4"][cd]
        df["risk_on"] = R["risk_on"][cd]
    return df.reset_index(drop=True)


def pit_train_ok(panel, h: int, tr_end: str) -> np.ndarray:
    """严格 PIT：信号日 T 的 h 期标签用的是 T+1..T+1+h 的开盘，
    要求 T+1+h <= tr_end（即该标签在训练折末之前完全实现）。"""
    e = int(np.searchsorted(panel["days"], tr_end))
    return (panel["cand_day"] + 1 + h) <= e


def gate_mask(df, gate: str) -> np.ndarray:
    return np.asarray(LR.GATES[gate]["fn"](df), bool)


def filter_mask(df, filt: str) -> np.ndarray:
    return np.asarray(LR.FILTERS[filt]["fn"](df), bool)


def day_rank(df, col: str) -> np.ndarray:
    """当日候选内百分位（0..1）；单日单票给 0.5。"""
    g = df.groupby("signal_date")[col]
    r = g.rank(pct=True, method="average")
    return np.asarray(r.values, float)


def robust_z(x) -> np.ndarray:
    x = np.asarray(x, float)
    m = np.isfinite(x)
    if m.sum() < 5:
        return x
    med = np.median(x[m])
    q1, q3 = np.percentile(x[m], [25, 75])
    s = (q3 - q1) / 1.349
    if not np.isfinite(s) or s <= 1e-9:
        s = np.nanstd(x[m]) + 1e-9
    return (x - med) / s


def run_signals(ctx, signals: dict, hold: int) -> dict:
    r = E.run_signals(ctx, signals, hold)
    return {k: v for k, v in r.items() if k != "trades"}


def evaluate(df, ctx, score_col, mask, hold, name, meta=None) -> dict | None:
    """三折 walk-forward：池化 + 每折（n / 相对上证胜率 / 累计 / MDD）。"""
    sig = E.top1_signals(df, ctx, score_col, mask)
    if not sig:
        return None
    folds = []
    for fname, tr_end, ts, te in FOLDS:
        sm = {k: v for k, v in sig.items() if ts <= ctx.rows_days[k] <= te}
        folds.append({"name": fname, **run_signals(ctx, sm, hold)})
    tot = run_signals(ctx, sig, hold)
    out = {"name": name, "score": score_col, "hold": hold,
           "n": tot["n"], "ex_win": tot["ex_win"], "ex_mean": tot["ex_mean"],
           "cum": tot["cum"], "mdd": tot["mdd"], "raw_win": tot["raw_win"],
           "signals": tot["signals"], "folds": folds}
    if meta:
        out.update(meta)
    return out


def rank_ic(df, score_col, label_col, fold=None) -> float:
    sub = df if fold is None else df[df.fold == fold]
    x = np.asarray(sub[score_col], float)
    y = np.asarray(sub[label_col], float)
    m = np.isfinite(x) & np.isfinite(y)
    if m.sum() < 20:
        return float("nan")
    from scipy.stats import spearmanr
    return float(spearmanr(x[m], y[m]).correlation)


def ic_table(df, score_cols, label_col, folds=None) -> dict:
    folds = folds or [f[0] for f in FOLDS]
    out = {}
    for sc in score_cols:
        out[sc] = {f: round(rank_ic(df, sc, label_col, f), 4) for f in folds}
        out[sc]["ALL"] = round(rank_ic(df, sc, label_col), 4)
    return out
