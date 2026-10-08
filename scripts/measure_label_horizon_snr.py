#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""标签期限信噪比剖面（只读研究工具，不参与选股链路）。

回答的问题
----------
「金融时序里，预测能力是否随标签期限 h 先升后降（信噪比拐点）」——
把这个问题落到**本系统自己的池子**上量化，而不是引用外部结论。

口径（必须随结论一起报，否则数字无意义）
----------------------------------------
1. 价格源：`data/daily/*.json` 的 `pct_chg`（tushare `daily` 的 `pre_close` 为除权价）
   ⇒ 链式累乘成总收益指数。**全程单一复权基准**，不会像「两套价格源混用」那样
   造出假跳空。
2. 信号固定为「过去的 5 日 / 20 日收益」，**不随 h 变** —— 这样曲线的横轴才是
   纯粹的期限效应，而不是「换了信号」。
3. 预测上限用 `R² ≈ IC²`（双变量正态下一元线性回归的可解释方差上限），
   IC = 每日跨截面 Spearman(信号, 前 h 日收益) 的时序均值。
4. 另给「可交易」变体：剔除**入场日已涨/跌停**的样本（买不进/卖不出）。
   这会把「机制上抓不到的收益」从 IC 里剔除，是纪律 4「过可交易性约束」在这里的落地。
5. 噪声结构：每日横截面标准差的中位数，并与 `std(R_h)/std(R_1)` 对比
   —— 若恰为 `sqrt(h)` 则说明是纯随机游走累积；**大于 `sqrt(h)` 即为「超额特质波动」**。

★ 已知局限（本工具**不足以支撑改任何参数**，务必连着结论一起说）
  · 池子是主题成分股（`ths_member` 无 PIT）⇒ 有幸存者偏差 ⇒ **只能读相对结论**。
  · 单窗口，前 h 日收益的窗口互相重叠 ⇒ 上表 naive t 值**被高估**，不可当显著性用。
  · 信号只有 s5/s20 两族，不代表本系统的真实因子。
  · 因此：结论用于「知道上限在哪」，**不用于调参**（纪律 31 亦禁止）。

用法
----
  E:/anaconda3/python.exe scripts/measure_label_horizon_snr.py
  E:/anaconda3/python.exe scripts/measure_label_horizon_snr.py --out data/backtest/xxx.json
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import sys
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
DAILY = ROOT / "data" / "daily"
HORIZONS = [1, 2, 3, 5, 8, 10, 15, 20, 30, 40, 60, 90, 120]


def limit_pct(code: str) -> float:
    """涨跌停幅度 —— 按板块推断（用于剔除不可交易样本）。"""
    n = code.split(".")[0]
    if n.startswith(("688", "689", "300", "301")):
        return 20.0
    if n.startswith(("8", "4", "9")):
        return 30.0
    return 10.0


def rankdata(a: np.ndarray) -> np.ndarray:
    """平均秩（不引 scipy，保持依赖表不变）。"""
    o = np.argsort(a, kind="mergesort")
    r = np.empty(len(a), dtype=float)
    r[o] = np.arange(1, len(a) + 1, dtype=float)
    s = a[o]
    i = 0
    while i < len(s):
        j = i
        while j + 1 < len(s) and s[j + 1] == s[i]:
            j += 1
        if j > i:
            r[o[i:j + 1]] = (i + j + 2) / 2.0
        i = j + 1
    return r


def load_matrix() -> tuple[np.ndarray, np.ndarray, list[str], list[str]]:
    stocks, dates_set, raw = [], set(), {}
    for f in sorted(glob.glob(str(DAILY / "*.json"))):
        code = os.path.basename(f)[:-5].replace("_", ".")
        rows = json.load(open(f, encoding="utf-8"))
        d = {r["trade_date"]: float(r["pct_chg"]) for r in rows}
        if not d:
            continue
        raw[code] = d
        stocks.append(code)
        dates_set.update(d)
    dates = sorted(dates_set)
    T, N = len(dates), len(stocks)
    R = np.full((T, N), np.nan)
    for j, c in enumerate(stocks):
        col = R[:, j]
        for i, dt in enumerate(dates):
            v = raw[c].get(dt)
            if v is not None:
                col[i] = v
    return R, dates, stocks, dates


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=None, help="输出 JSON 路径（默认写到 data/backtest/）")
    a = ap.parse_args()

    R, dates, stocks, _ = load_matrix()
    T, N = R.shape
    if T < 130 or N < 100:
        print(f"[snr] 数据不足（{N} 只 × {T} 天），退出", file=sys.stderr)
        return 1
    lim = np.array([limit_pct(c) for c in stocks])
    valid = ~np.isnan(R)
    lim_hit = valid & (np.abs(R) >= (lim[None, :] - 0.2))
    P = np.cumprod(1.0 + np.where(valid, R, 0.0) / 100.0, axis=0)
    print(f"[snr] 池子 {N} 只 × {T} 个交易日（{dates[0]}~{dates[-1]}）", file=sys.stderr)

    res: dict = {}
    for h in HORIZONS:
        fwd = np.full((T, N), np.nan)
        fwd[:T - h] = P[h:] / P[:T - h] - 1.0
        ok = valid & np.roll(valid, -h, axis=0)
        ok[T - h:] = False
        tradable = ok & ~lim_hit

        for sname, base in (("s5", 5), ("s20", 20)):
            sig = np.full((T, N), np.nan)
            sig[base:] = P[base:] / P[:T - base] - 1.0
            sigok = valid & np.roll(valid, -base, axis=0)
            sigok[:base] = False
            for mode, mask in (("all", ok), ("tradable", tradable)):
                ics, ns = [], []
                for t in range(T):
                    m = mask[t] & sigok[t] & ~np.isnan(sig[t]) & ~np.isnan(fwd[t])
                    n = int(m.sum())
                    if n < 100:
                        continue
                    x = rankdata(sig[t][m])
                    y = rankdata(fwd[t][m])
                    x = x - x.mean()
                    y = y - y.mean()
                    d = float(np.sqrt((x * x).sum() * (y * y).sum()))
                    if d <= 0:
                        continue
                    ics.append(float((x * y).sum() / d))
                    ns.append(n)
                if not ics:
                    continue
                arr = np.array(ics)
                sd = float(arr.std(ddof=1)) if len(arr) > 1 else 0.0
                res[f"h{h}|{sname}|{mode}"] = {
                    "h": h, "sig": sname, "mode": mode,
                    "n_days": len(arr), "n_xs_median": int(np.median(ns)),
                    "ic_mean": float(arr.mean()), "ic_std": sd,
                    "ic_ir": float(arr.mean() / sd) if sd > 0 else 0.0,
                    # ★ naive t：窗口重叠 ⇒ 高估，**不得当显著性用**
                    "ic_t_naive": float(arr.mean() / (sd / np.sqrt(len(arr)))) if sd > 0 else 0.0,
                    "ic_win": float((np.sign(arr) == np.sign(arr.mean())).mean()),
                    "r2_ceiling": float(arr.mean() ** 2),
                }

        mm = ok & ~np.isnan(fwd)
        xs_std, xs_mean = [], []
        for t in range(T):
            v = fwd[t][mm[t]]
            if len(v) < 100:
                continue
            xs_std.append(float(v.std(ddof=1)))
            xs_mean.append(float(v.mean()))
        if xs_std:
            res[f"noise|h{h}"] = {"h": h, "n_days": len(xs_std),
                                  "xs_std_med": float(np.median(xs_std)),
                                  "xs_mean_med": float(np.median(xs_mean))}

    base_std = res.get("noise|h1", {}).get("xs_std_med")
    for h in HORIZONS:
        k = f"noise|h{h}"
        if k in res and base_std:
            res[k]["disp_vs_rw"] = float(res[k]["xs_std_med"] / (base_std * (h ** 0.5)))

    out = Path(a.out) if a.out else (ROOT / "data" / "backtest" /
                                     f"label_horizon_snr_{dates[0]}_{dates[-1]}.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({
        "universe": {"n_stocks": N, "n_days": T, "start": dates[0], "end": dates[-1]},
        "horizons": HORIZONS,
        "spec": ("pct_chg 链式指数；信号=过去 5/20 日收益（固定）；"
                 "IC=跨截面 Spearman 的时序均值；R²上限≈IC²；"
                 "tradable=剔除入场日涨跌停"),
        "limitations": [
            "池子为 ths_member 成分股且无 PIT ⇒ 幸存者偏差 ⇒ 只读相对结论",
            "前 h 日收益窗口重叠 ⇒ naive t 高估，不可当显著性用",
            "单窗口，信号仅 s5/s20 ⇒ 本工具不足以支撑改任何参数（纪律 31）",
        ],
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "results": res,
    }, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[snr] → {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
