#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""2022–2026 同群分类 A21337 选股（full universe, as-of wave groups）研究脚本。

输入：data/live/a21337/group_backtest/full_features.parquet（全主板 2022–2026 特征，已重建）
      full_tape/recent 的市场/成交/退出、323 概念池的证据与 order
输出：data/live/a21337/group_backtest/selection_2022_2026.json
不修改 live、计划或飞书；仅用于历史对照。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from research.p01.business_grid.discovery import (  # noqa: E402
    decision_set as ds,
    full_tape as ft,
    line_menu as lm,
    reversal_base as rb,
)

OUT = ROOT / "data/live/a21337/group_backtest"


def add_group_fields(x: pd.DataFrame) -> pd.DataFrame:
    """按 (t, wave) as-of 组重算组等权趋势/组内同伴；wave<0 用单股 singleton。"""
    out = x.copy()
    keys = []
    for t, g in out.groupby("t", sort=False):
        wave = g["wave"].to_numpy(int)
        key = np.where(wave >= 0, t * 1_000_000 + wave.astype(np.int64), t * 1_000_000 + 900000 + g.index.to_numpy(np.int64))
        keys.append(pd.Series(key, index=g.index))
    out["_g"] = pd.concat(keys).sort_index()
    # 组基础统计
    gb = out.groupby("_g", sort=False)
    agg = gb.agg(
        n=("j", "size"), r1=("r1", "mean"), r5=("r5", "mean"), r20=("r20", "mean"),
        price=("price", "mean"), ma5=("ma5", "mean"), ma20=("ma20", "mean"),
        up=("r1", lambda s: float((s > 0).mean())),
    )
    for c in ("r1", "r5", "r20", "price", "ma5", "ma20"):
        out["g_" + c] = out["_g"].map(agg[c]).astype("float32")
    out["g_n"] = out["_g"].map(agg["n"]).astype("int32")
    out["g_up"] = out["_g"].map(agg["up"]).astype("float32")
    with np.errstate(invalid="ignore", divide="ignore"):
        c_ma5 = np.where(out["g_ma5"] > 0, out["g_price"] / out["g_ma5"] - 1.0, 0.0)
        c_ma20 = np.where(out["g_ma20"] > 0, out["g_price"] / out["g_ma20"] - 1.0, 0.0)
    out["c_r1"] = out["g_r1"]; out["c_r5"] = out["g_r5"]; out["c_r20"] = out["g_r20"]
    out["c_ma5"] = c_ma5; out["c_ma20"] = c_ma20
    out["c_bull"] = (c_ma20 > 0).astype("float32")
    out["c_normal"] = 1.0; out["c_prior5"] = out["g_r5"]
    out["same"] = out["g_n"]; out["theme_n"] = out["g_n"]
    out["group_ret"] = out["g_r1"]; out["group_up"] = out["g_up"]
    out["companions"] = (out["g_n"] - 1).astype("float32")
    out["participation"] = out["g_up"]
    out["weak"] = ((out["c_ma20"] <= 0) | (out["g_r5"] <= 0)).astype("float32")
    out["strong"] = ((out["c_ma20"] > 0) & (out["g_r5"] > 0) & (out["g_up"] >= 0.5)).astype("float32")
    out["agree"] = 1.0; out["agreed"] = 1.0; out["clear"] = 1.0
    out["corr_best"] = 0.5; out["corr_second"] = 0.4
    out["ratio"] = 0.0; out["verified"] = 0.0
    out["theme"] = out["_g"]
    return out


def select(groups: pd.DataFrame, market: pd.DataFrame):
    days = list(market["day"].astype(str))
    intra = groups["intra"].to_numpy(int)
    x = groups.copy()
    x["intra"] = intra
    z = SimpleNamespace(points=x, days=np.array(days))
    valid, scores = rb.stocks(z)
    # Gate 33: A21337 side market=33
    gate_all = ds.li.markets(market)[1]
    gate = gate_all[33]
    # branch 1 (259 repair): supports = sources>=1 | verified==1；full 特征用 endorsed 作为 verified。
    supports = (x["endorsed"].to_numpy() == 1)
    rows = valid[1] & supports
    cols = [8, 9, 10, 11]
    passing = np.zeros(len(x), dtype=np.int16)
    for w in cols:
        passing += (x["prev" + str(w)].to_numpy(np.float32) < -6.25)
    accepted = rows & (passing > len(cols) // 2)
    ones = np.ones(len(x), dtype=np.int16)
    b1 = rb.choices(z, ones, scores[1], accepted, pd.DataFrame([{"mask": 1, "need": 1}]))[0]
    b1 = np.where(gate, b1, -1)
    # branch 2 (62 launch): flags[2] from launch mask; line=5
    menu = lm.windows()
    opts = menu.iloc[[5]]
    b2 = rb.choices(z, x["launch"].to_numpy(np.int32), scores[2], valid[2], opts)[0]
    b2 = np.where(gate, b2, -1)
    adv = market["advance"].to_numpy(float)
    chosen = np.where(adv >= 0.5, b1, b2).astype(np.int32)
    # 只保留 target 当天有候选的日
    out = []
    for ti, row in enumerate(chosen):
        if int(row) < 0:
            continue
        r = x.iloc[int(row)]
        out.append({
            "date": days[ti], "side": 54 if adv[ti] >= 0.5 else 75,
            "t": int(r["t"]), "j": int(r["j"]), "wave": int(r["wave"]) if pd.notna(r["wave"]) else -1,
            "code": "", "row": int(row),
        })
    return out, z


def main():
    t0 = time.time()
    x = pd.read_parquet(OUT / "full_features.parquet")
    print("features", x.shape, "elapsed", round(time.time() - t0, 1), flush=True)
    x = add_group_fields(x)
    market = pd.read_csv(ft.DIR / "recent" / "market.csv", dtype={"day": str})
    print("groups", x["_g"].nunique(), "days", market.shape, "elapsed", round(time.time() - t0, 1), flush=True)
    cand, z = select(x, market)
    codes = np.load(ft.DIR / "recent" / "execution.npz", allow_pickle=True)["codes"]
    for c in cand:
        c["code"] = str(codes[c["j"]])
    # 基准
    base = pd.read_parquet(ROOT / "artifacts/p01_business_replacement_20261215/discovery/reviewed/gross/strict/guarded/relearn/tapes/decisions/witness/history/anchors/accounts/source/base/base/orders.parquet")
    base = base[(base.algo.astype(str) == "A21337") & (base.begin >= 2022)].copy()
    base["signal"] = base["signal"].astype(str)
    base_days = base.groupby("signal").first().reset_index()
    out = {
        "window": "2022-01-04..2026-12-04",
        "group_candidates": len(cand),
        "baseline_orders": len(base),
        "baseline_days": int(len(base_days)),
        "group_days": int(len({c["date"] for c in cand})),
        "events": cand,
        "elapsed": round(time.time() - t0, 1),
        "note": "full universe as-of wave groups; 复用 A21337 259/62 规则；标签仅 ex-post；尚未接账户/卖点回测。",
    }
    (OUT / "selection_2022_2026.json").write_text(json.dumps(out, ensure_ascii=False, indent=2) + chr(10), encoding="utf-8")
    print(json.dumps({k: v for k, v in out.items() if k != "events"}, ensure_ascii=False, indent=2))
    print("sample", cand[:5])
    print("elapsed", round(time.time() - t0, 1), flush=True)


if __name__ == "__main__":
    main()
