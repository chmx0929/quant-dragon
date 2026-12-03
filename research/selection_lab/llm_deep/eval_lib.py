#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""评测库：与生产/基线完全一致的 1 仓短线口径（short_horizon.simulate + 相对上证胜率）。"""
from __future__ import annotations

import pickle
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
import scripts.backtest_plan_portfolio as B  # noqa: E402
from quant.backtest.short_horizon import ShortConfig, simulate  # noqa: E402

ROWS = ROOT / "research/selection_lab/rows_prod.pkl"
CACHE = ROOT / "data/backtest/cache/marketx_20220104_20261127.pkl"
V5 = ["dist20", "ma20_abs", "lnamt", "vr", "pct", "mom3", "ret5", "close_pos", "heat",
      "rel_pct", "turnover", "lncirc", "atr_pct", "gap", "idx_pct", "regime_up",
      "regime_down", "c3_rank"]
FOLDS = [("2025H1", "20241231", "20250101", "20250630"),
         ("2025H2", "20250630", "20250701", "20251231"),
         ("2026", "20251231", "20260101", "20261127")]


class Ctx:
    def __init__(self):
        obj = pickle.loads(ROWS.read_bytes())
        self.rows_days = [str(d) for d in obj["days"]]
        self.di = {d: i for i, d in enumerate(self.rows_days)}
        self.rows = obj["rows"]
        self.df = pd.DataFrame([r for d in sorted(obj["rows"]) for r in obj["rows"][d]])
        self.df["signal_date"] = self.df["signal_date"].astype(str)
        self.mkt = pickle.loads(CACHE.read_bytes())
        pro = B.TX._pro()
        idx = pro.index_daily(ts_code="000001.SH", start_date="20220101",
                              end_date="20261231").sort_values("trade_date")
        self.idxopen = {str(r["trade_date"]): float(r["open"]) for _, r in idx.iterrows()}
        self.idxpct = {str(r["trade_date"]): float(r["pct_chg"]) for _, r in idx.iterrows()}
        self.idxclose = {str(r["trade_date"]): float(r["close"]) for _, r in idx.iterrows()}
        bd = ROOT / "research/selection_lab/llm_deep/breadth.pkl"
        if bd.exists():
            self.breadth = pickle.loads(bd.read_bytes())
        else:
            self.breadth = {d: float(np.mean([1.0 if float(q.get("pct_chg") or 0) > 0 else 0.0
                                             for q in self.mkt[d].values()]))
                            for d in self.rows_days if d in self.mkt}
            bd.write_bytes(pickle.dumps(self.breadth, protocol=4))
        self._labels = {}

    def label(self, h: int) -> pd.Series:
        """T+1 开盘 → T+1+h 开盘，个股减上证（与 simulate 的开盘口径一致）。"""
        if h in self._labels:
            return self._labels[h]
        out = []
        for r in self.df.to_dict("records"):
            i = self.di.get(r["signal_date"])
            if i is None or i + 1 + h >= len(self.rows_days):
                out.append(np.nan); continue
            ed, xd = self.rows_days[i + 1], self.rows_days[i + 1 + h]
            c = str(r["code"])
            q0 = (self.mkt.get(ed) or {}).get(c); q1 = (self.mkt.get(xd) or {}).get(c)
            if not q0 or not q1:
                out.append(np.nan); continue
            try:
                e = float(q0.get("open") or 0); x = float(q1.get("open") or 0)
                ie = self.idxopen[ed]; ix = self.idxopen[xd]
                if e <= 0 or x <= 0 or not ie or not ix:
                    out.append(np.nan); continue
                out.append((x / e - 1) - (ix / ie - 1))
            except (TypeError, ValueError, KeyError):
                out.append(np.nan)
        s = pd.Series(out, index=self.df.index)
        self._labels[h] = s
        return s

    def enrich(self) -> pd.DataFrame:
        df = self.df.copy()
        for h in (1, 2, 3):
            df[f"ex{h}"] = self.label(h).values
        df["breadth"] = df.signal_date.map(self.breadth)
        df["idx_pct_t"] = df.signal_date.map(self.idxpct)
        return df


def run_signals(ctx: Ctx, signals: dict, hold: int, continuous: bool = True) -> dict:
    """signals: {rows_day_idx: [ {code,theme,signal_date,amount_yuan}, ...]}"""
    cfg = ShortConfig(hold_days=hold, capital=1_000_000, max_positions=1, per_theme=1,
                      stop_pct=0.0, exit_mode="open")
    sim = simulate(ctx.rows_days, ctx.mkt, signals, cfg)
    ex = []
    for t in sim["trades"]:
        ed = str(t.get("entry_date")); xd = str(t.get("exit_date"))
        if ed not in ctx.idxopen or xd not in ctx.idxopen:
            continue
        ex.append(float(t["exit_price"]) / float(t["entry_price"]) - 1
                  - (ctx.idxopen[xd] / ctx.idxopen[ed] - 1))
    ex = np.asarray(ex, float)
    return {"n": sim["n_trades"], "cum": sim["return_pct"], "mdd": sim["max_drawdown_pct"],
            "raw_win": sim["win_pct"],
            "ex_win": round(float((ex > 0).mean()) * 100, 1) if len(ex) else None,
            "ex_mean": round(float(ex.mean()) * 100, 3) if len(ex) else None,
            "ex_std": round(float(ex.std()) * 100, 3) if len(ex) > 1 else None,
            "trades": sim["trades"], "signals": int(sum(len(v) for v in signals.values()))}


def top1_signals(df: pd.DataFrame, ctx: Ctx, score_col: str, mask: np.ndarray | pd.Series,
                 ascending: bool = False) -> dict:
    sub = df[mask].copy()
    sub = sub[np.isfinite(sub[score_col])]
    sig = {}
    for day, g in sub.groupby("signal_date"):
        g = g.sort_values(score_col, ascending=ascending).head(1)
        if g.empty:
            continue
        r = g.iloc[0]
        sig[ctx.di[day]] = [{"code": r["code"], "theme": r["theme"], "signal_date": day,
                             "amount_yuan": float(r.get("amount_yuan") or 0)}]
    return sig
