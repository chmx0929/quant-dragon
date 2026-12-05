#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""买入执行价实验：开盘市价 vs 10:00 市价 vs 限价(-δ)→10:00 兜底。

为什么可以「事后重算」而不必重跑内核
------------------------------------
`MAX_POS=1`、仓位固定 100%，内核的复利只作用于收益本身，**不参与任何选股/退出判断**。
因此换一个买价只会改变该笔的收益率，不会改变「买哪只、哪几天持有、何时卖」——
在同一信号集上做执行价 overlay 是**精确**的，不是近似。

口径
----
· 入场日 = 回测的 `d`（信号次日）；出场价由 `entry_px×(1+ret)` 反推（= 内核的成交价）；
· `p1000` = 09:59 那根 1 分钟 bar 的收盘（即 10:00 前的最后成交价）；
· 限价 = `open×(1-δ%)`：若 [09:30,10:00) 的最低价触及该价 ⇒ 按限价成交（视为已成交），
  否则 10:00 市价兜底。**未建模排队/部分成交**，属于乐观假设，需在结论里标注。
· 不含成本（与主口径一致，`COST=0`）。

用法
----
    python scripts/v7_entry_exec.py --src reports/v7_base_latest.json
    python scripts/v7_entry_exec.py --limit 0.2,0.3,0.4,0.5
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(r"E:/quant-dragon")
MIN_DIR = ROOT / "data" / "minute" / "by_stock"
DEFAULT_SRC = ROOT / "reports" / "v7_base_latest.json"


def _bars(code: str, day: str):
    p = MIN_DIR / f"{code.replace('.', '_')}.parquet"
    if not p.exists():
        return None
    df = pd.read_parquet(p, columns=["trade_time", "open", "close", "low", "high", "vol"])
    tt = pd.to_datetime(df["trade_time"])
    m = (tt.dt.strftime("%Y%m%d") == day).to_numpy()
    if not m.any():
        return None
    sub = df.loc[m].copy()
    sub["t"] = pd.to_datetime(sub["trade_time"])
    return sub.sort_values("t")


def _stats(rets: np.ndarray) -> dict:
    p = np.cumprod(1 + rets)
    peak = np.maximum.accumulate(p)
    return {"n": int(len(rets)), "cum": round(float(p[-1] - 1) * 100, 2),
            "mdd": round(float(((peak - p) / peak).max()) * 100, 2),
            "mean": round(float(rets.mean()) * 100, 3),
            "median": round(float(np.median(rets)) * 100, 3),
            "win": round(float((rets > 0).mean()) * 100, 1)}


def main() -> int:
    ap = argparse.ArgumentParser(description="v7 买入执行价 overlay")
    ap.add_argument("--src", default=str(DEFAULT_SRC))
    ap.add_argument("--limit", default="0.2,0.3,0.4,0.5", help="限价档位（%，相对开盘价）")
    ap.add_argument("--out", default=str(ROOT / "reports" / "v7_entry_exec_20261205.json"))
    a = ap.parse_args()

    d = json.loads(Path(a.src).read_text(encoding="utf-8"))
    trades = d.get("trades") or []
    if not trades:
        print("[exec] 无 trades", file=sys.stderr)
        return 2
    deltas = [float(x) for x in a.limit.split(",") if x.strip()]

    rows = []
    for t in trades:
        bar = _bars(t["c"], str(t["d"]))
        if bar is None or bar.empty:
            continue
        op = float(bar["open"].to_numpy(float)[0])
        t0 = bar["t"].iloc[0].normalize()
        m30 = (bar["t"] < t0 + pd.Timedelta(minutes=600)).to_numpy()
        if not m30.any():
            continue
        cl = bar["close"].to_numpy(float)
        vl = bar["vol"].to_numpy(float)
        lo = bar["low"].to_numpy(float)
        p1000 = float(cl[m30][-1])
        vw = float((cl[m30] * vl[m30]).sum() / vl[m30].sum()) if vl[m30].sum() > 0 else np.nan
        low30 = float(lo[m30].min())
        exit_px = float(t["entry_px"]) * (1 + float(t["ret"]) / 100.0)
        rows.append({"d": str(t["d"]), "c": t["c"], "why": t.get("why"),
                     "open": op, "p1000": p1000, "vwap30": vw, "low30": low30,
                     "exit_px": exit_px})
    if not rows:
        print("[exec] 分钟数据未覆盖任何成交", file=sys.stderr)
        return 2
    r = pd.DataFrame(rows)
    print(f"样本 {len(r)} / {len(trades)} 笔（分钟数据覆盖）\n")

    scen = {}
    # 基准：开盘市价
    scen["open"] = r["exit_px"].to_numpy() / r["open"].to_numpy() - 1
    scen["mkt_1000"] = r["exit_px"].to_numpy() / r["p1000"].to_numpy() - 1
    scen["vwap30"] = r["exit_px"].to_numpy() / r["vwap30"].to_numpy() - 1
    for dl in deltas:
        lim = r["open"].to_numpy() * (1 - dl / 100.0)
        filled = r["low30"].to_numpy() <= lim
        px = np.where(filled, lim, r["p1000"].to_numpy())
        scen[f"limit_{dl:g}"] = (r["exit_px"].to_numpy() / px - 1, float(filled.mean() * 100))

    base = _stats(scen["open"])
    print(f"{'方案':<14}{'笔数':>4}{'胜率':>7}{'累计':>11}{'已实现回撤':>10}{'均值':>8}{'中位':>8}{'成交率':>8}")
    out = {"src": str(a.src), "n": len(r), "base": base, "scenarios": {}}
    for k, v in scen.items():
        rate = None
        if isinstance(v, tuple):
            v, rate = v
        st = _stats(v)
        out["scenarios"][k] = {**st, "filled_pct": rate}
        tag = "开盘市价" if k == "open" else ("10:00市价" if k == "mkt_1000" else
                                             ("30分VWAP" if k == "vwap30" else f"限价-{k.split('_')[1]}%"))
        print(f"{tag:<14}{st['n']:>4}{st['win']:>6.1f}%{st['cum']:>+10.1f}%"
              f"{st['mdd']:>9.2f}%{st['mean']:>+7.2f}%{st['median']:>+7.2f}%"
              f"{(f'{rate:.0f}%' if rate is not None else '—'):>8}")

    # 追高代价：10:00 价相对开盘
    gap = (r["p1000"].to_numpy() / r["open"].to_numpy() - 1) * 100
    print(f"\n10:00 价 vs 开盘价：均值 {gap.mean():+.3f}%｜中位 {np.median(gap):+.3f}%"
          f"｜更高占比 {(gap > 0).mean() * 100:.0f}%｜p90 {np.percentile(gap, 90):+.2f}%")
    out["p1000_vs_open"] = {"mean": round(float(gap.mean()), 3),
                            "median": round(float(np.median(gap)), 3),
                            "higher_pct": round(float((gap > 0).mean() * 100), 1),
                            "p90": round(float(np.percentile(gap, 90)), 2)}
    Path(a.out).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n产物：{a.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
