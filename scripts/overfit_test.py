#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""★ 过拟合检验（P0-C，2026-10-01）—— 回答「96 组网格选出的冠军是不是运气」。

背景
----
本项目靠「结构稳健 + 一次人工风险偏好判断」选主路径，**刻意不用『收益率第一』**。
但那个判断至今只有间接证据（单次留出 OOS 崩塌、Spearman −0.274、安慰剂 p=0.2059 不显著）。
本脚本补两个**量化选参的行业标准**过拟合检验：

1. **CSCV-PBO**（Bailey / Borwein / López de Prado / Zhu, 2015）
   Combinatorially Symmetric Cross-Validation → **回测过拟合概率**。
   把时间轴切成 S 个等长块，穷举「一半做 IS、一半做 OOS」的组合；
   每次挑 IS 最优的配置，看它在 OOS 的**相对排名**。
   **PBO = IS 冠军落到 OOS 中位数以下的组合占比。**
   - PBO ≈ 0 → 选参过程稳健；PBO ≥ 0.5 → **选了等于没选**（纯噪声）。

2. **Deflated Sharpe Ratio**（Bailey & López de Prado, 2014）
   把「试了 N 个配置」这件事**直接扣进 Sharpe 的显著性**：
   DSR = PSR(SR_bench)，其中 SR_bench = N 次独立试验下**期望最大 Sharpe**。
   同时校正**偏度 / 峰度**（收益非正态）。DSR > 0.95 才算「扣掉多重检验后仍显著」。

⚠️ 局限（必须连结论一起读）
- DSR 的 N 次试验假定**相互独立**；本项目 96 个配置共享同一批标的与信号 ⇒ **高度相关**
  ⇒ 该假设下的 SR_bench **偏低**、DSR **偏乐观**（即：真实情况只会更差，不会更好）。
- PBO 只度量「选参过程」的稳健性，**不校正成分股前视偏差**（见 `member_audit.py`）。
- 两个指标都只吃**收益矩阵**，不关心策略逻辑 ⇒ 是必要条件不是充分条件。

用法
----
    E:/anaconda3/python.exe scripts/overfit_test.py
    E:/anaconda3/python.exe scripts/overfit_test.py --grid data/backtest/main_path_grid_curves.json  # 纯量价对照
输出：data/backtest/overfit_<date>.json
"""
from __future__ import annotations

import json
import math
import sys
from datetime import datetime
from itertools import combinations
from pathlib import Path
from statistics import NormalDist

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

OUT_DIR = ROOT / "data" / "backtest"
_ND = NormalDist()
_EULER = 0.5772156649015329


def _returns(curve: list[float]) -> list[float]:
    out = []
    for i in range(1, len(curve)):
        a, b = curve[i - 1], curve[i]
        out.append((b / a - 1.0) if a > 0 else 0.0)
    return out


def _sharpe_arr(M: np.ndarray) -> np.ndarray:
    """按列（配置）算未年化 Sharpe。M: k×N。"""
    mu = M.mean(axis=0)
    sd = M.std(axis=0, ddof=1) if M.shape[0] > 1 else np.zeros(M.shape[1])
    return np.where(sd > 1e-15, mu / np.where(sd > 1e-15, sd, 1.0), 0.0)


def _skew_kurt(rs: list[float]) -> tuple[float, float]:
    n = len(rs)
    if n < 4:
        return 0.0, 3.0
    a = np.asarray(rs, dtype=float)
    m, sd = a.mean(), a.std(ddof=1)
    if sd < 1e-15:
        return 0.0, 3.0
    m3 = ((a - m) ** 3).mean()
    m4 = ((a - m) ** 4).mean()
    return float(m3 / sd ** 3), float(m4 / sd ** 4)


def cscv_pbo(rets: list[list[float]], n_blocks: int = 12) -> dict:
    """CSCV 回测过拟合概率。rets: T×N（每行一期、每列一个配置）。"""
    M = np.asarray(rets, dtype=float)
    T, N = M.shape
    if n_blocks % 2:
        n_blocks += 1
    if T < n_blocks * 2:
        return {"error": f"样本太短：T={T} < 2*{n_blocks}"}
    blk = T // n_blocks
    blocks = [list(range(i * blk, (i + 1) * blk)) for i in range(n_blocks)]
    half = n_blocks // 2
    tie = np.arange(N) * 1e-12  # 确定性 tiebreak（纪律 7：并列取最小下标）

    logits = []
    n_below = 0
    n_combos = 0
    for combo in combinations(range(n_blocks), half):
        is_idx = [i for b in combo for i in blocks[b]]
        oos_idx = [i for b in range(n_blocks) if b not in combo for i in blocks[b]]
        is_sr = _sharpe_arr(M[is_idx, :])
        best = int(np.argmax(is_sr + tie))
        oos_sr = _sharpe_arr(M[oos_idx, :])
        rank = int((oos_sr < oos_sr[best]).sum()) + 1
        omega = min(max(rank / (N + 1), 1e-6), 1 - 1e-6)
        logits.append(math.log(omega / (1 - omega)))
        if omega < 0.5:
            n_below += 1
        n_combos += 1

    pbo = n_below / n_combos if n_combos else float("nan")
    return {
        "n_blocks": n_blocks, "block_len": blk, "n_combos": n_combos,
        "n_configs": N, "pbo": round(pbo, 4),
        "median_logit": round(sorted(logits)[len(logits) // 2], 4),
        "verdict": ("选参过程稳健（PBO<0.2）" if pbo < 0.2 else
                    "选参过程可疑（0.2≤PBO<0.5）" if pbo < 0.5 else
                    "★ 选了等于没选（PBO≥0.5，纯噪声）"),
    }


def deflated_sharpe(rets: list[list[float]], n_trials: int | None = None) -> dict:
    """Deflated Sharpe Ratio：把「试了 N 次」扣进 Sharpe 显著性。"""
    M = np.asarray(rets, dtype=float)
    T, N = M.shape
    n_trials = n_trials or N
    srs = _sharpe_arr(M)
    v = float(np.std(srs, ddof=1)) if N > 1 else 0.0
    sr0 = 0.0
    if N > 1 and v > 0:
        sr0 = math.sqrt(v) * ((1 - _EULER) * _ND.inv_cdf(1 - 1.0 / n_trials)
                              + _EULER * _ND.inv_cdf(1 - 1.0 / (n_trials * math.e)))

    best = int(np.argmax(srs + np.arange(N) * 1e-12))
    rs = M[:, best].tolist()
    sr = float(srs[best])
    sk, ku = _skew_kurt(rs)
    denom = math.sqrt(max(1e-12, 1 - sk * sr + (ku - 1) / 4.0 * sr ** 2))
    dsr = _ND.cdf((sr - sr0) * math.sqrt(T - 1) / denom) if denom > 0 else float("nan")
    return {
        "n_trials": n_trials, "n_obs": T,
        "best_idx": best,
        "best_period_sharpe": round(sr, 5),
        "best_annualized_sharpe": round(sr * math.sqrt(252), 2),
        "expected_max_sharpe_under_N_trials": round(sr0, 5),
        "trial_sharpe_std": round(v, 5),
        "skew": round(sk, 3), "kurtosis": round(ku, 3),
        "dsr": round(dsr, 4),
        "dsr_at_n": {str(n): round(_dsr_at(srs, rs, T, n), 4) for n in sorted({N, 20, 8, 3})},
        "verdict": ("扣掉多重检验后仍显著（DSR>0.95）" if dsr > 0.95 else
                    "不显著（DSR≤0.95）：无法排除运气"),
        "caveat": "N 次试验假定独立；本项目配置共享标的/信号 ⇒ 相关性高。"
                  "相关会让「期望最大 Sharpe」的独立公式**高估** ⇒ 本 DSR 偏**保守**"
                  "（真实显著性应更高）。故以 dsr_at_n 的敏感性 + PBO 为主判据。",
    }


def _dsr_at(srs: np.ndarray, rs: list[float], T: int, n_trials: int) -> float:
    """给定试验数 N 下的 DSR（同一最优配置）。"""
    v = float(np.std(srs, ddof=1)) if len(srs) > 1 else 0.0
    if n_trials <= 1 or v <= 0:
        sr0 = 0.0
    else:
        sr0 = math.sqrt(v) * ((1 - _EULER) * _ND.inv_cdf(1 - 1.0 / n_trials)
                              + _EULER * _ND.inv_cdf(1 - 1.0 / (n_trials * math.e)))
    best = int(np.argmax(srs + np.arange(len(srs)) * 1e-12))
    sr = float(srs[best])
    sk, ku = _skew_kurt(rs)
    denom = math.sqrt(max(1e-12, 1 - sk * sr + (ku - 1) / 4.0 * sr ** 2))
    return _ND.cdf((sr - sr0) * math.sqrt(T - 1) / denom) if denom > 0 else float("nan")


def run(grid_path: Path, n_blocks: int = 12) -> dict:
    d = json.loads(grid_path.read_text(encoding="utf-8"))
    rows = [r for r in (d.get("results") or []) if r.get("equity_curve")]
    if not rows:
        raise SystemExit(f"{grid_path} 里没有带 equity_curve 的 results")
    labels = [str(r.get("label") or f"#{i}") for i, r in enumerate(rows)]
    curves = [r["equity_curve"] for r in rows]
    N = len(curves)
    T = min(len(c) for c in curves)
    # matrix[t][n] = 配置 n 在第 t 期的收益
    matrix = [[0.0] * N for _ in range(T - 1)]
    for n, c in enumerate(curves):
        rs = _returns([c[k] for k in range(T)])
        for t, v in enumerate(rs):
            matrix[t][n] = v

    pbo = cscv_pbo(matrix, n_blocks)
    dsr = deflated_sharpe(matrix, n_trials=len(rows))
    dsr["best_label"] = labels[dsr["best_idx"]]
    dsr["best_total_return_pct"] = rows[dsr["best_idx"]].get("total_return_pct")

    return {
        "mode": "overfit_test",
        "grid": grid_path.name,
        "n_configs": len(rows),
        "n_days": len(matrix),
        "window": d.get("window"),
        "pbo": pbo,
        "deflated_sharpe": dsr,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "limitations": [
            "PBO/DSR 只吃收益矩阵，不校正成分股前视偏差（见 member_audit）",
            "DSR 的独立试验假设对高度相关的网格偏乐观 ⇒ 真实只会更差",
            "两指标是必要条件不是充分条件：稳健 ≠ 有效",
        ],
    }


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    import argparse
    ap = argparse.ArgumentParser(description="过拟合检验（CSCV-PBO + Deflated Sharpe）")
    ap.add_argument("--grid", default=str(OUT_DIR / "main_path_grid_news_curves.json"))
    ap.add_argument("--blocks", type=int, default=12, help="CSCV 分块数（偶数）")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    gp = Path(args.grid)
    r = run(gp, args.blocks)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = Path(args.out) if args.out else OUT_DIR / f"overfit_{gp.stem}.json"
    out.write_text(json.dumps(r, ensure_ascii=False, indent=2), encoding="utf-8")

    p, ds = r["pbo"], r["deflated_sharpe"]
    print(f"\n[过拟合] 网格 {r['grid']}：{r['n_configs']} 配置 × {r['n_days']} 日")
    print(f"[PBO ] CSCV {p['n_blocks']} 块 / {p['n_combos']} 组合 → "
          f"**PBO = {p['pbo']}**  {p['verdict']}")
    print(f"[DSR ] 最优配置 = {ds['best_label']}")
    print(f"       逐期 Sharpe {ds['best_period_sharpe']} "
          f"（年化 {ds['best_annualized_sharpe']}）")
    print(f"       N={ds['n_trials']} 次试验下期望最大 Sharpe = "
          f"{ds['expected_max_sharpe_under_N_trials']}")
    print(f"       **DSR(N={ds['n_trials']}) = {ds['dsr']}**  {ds['verdict']}")
    print(f"       DSR 对试验数 N 的敏感性：{ds.get('dsr_at_n')}")
    print(f"\n[过拟合] → {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
