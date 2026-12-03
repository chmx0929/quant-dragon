#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""信号回测：KDJ/MACD 金叉 + 三日量能形态（可按需加均线共振）。

与 backtest_conditions.py 共用 marketx 面板、槽位模拟与费率；差异是**信号**：
  · 量能：第2天 < 第1天 < 第3天（v[T-1] < v[T-2] < v[T]）
  · 金叉：KDJ(K上穿D) 与 MACD(DIF上穿DEA) 同日或间隔 ≤ cross_window 个交易日
  · 共振（可选）：MA5 上穿 MA10，或成交量 MA5 上穿 MA10
  · T 日收盘出信号 → T+1 开盘买 → 持有 hold_days 个交易日 → 开盘卖
  · 剔除：科创/创业/北交、ST、上市不足 60 日、信号日涨跌停
  · 基准：上证指数同期收益（收盘到收盘）

用法
----
  E:/anaconda3/python.exe scripts/backtest_signal_strategy.py --input in.json --output out.json
"""
from __future__ import annotations

import argparse
import bisect
import json
import math
import pickle
import sys
import time
import warnings
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config.settings import MAIN_BOARD_PREFIX  # noqa: E402
from scripts.backtest_conditions import (  # noqa: E402
    CACHE_DIR, load_panel, load_st, metrics, monthly_returns, simulate,
)

INDEX_CACHE = CACHE_DIR / "index_000001SH_20240102_20261027.pkl"
DEFAULTS = {
    "start": "20240102",
    "end": "",
    "volume_pattern": True,
    "kdj_macd": True,
    "cross_window": 2,
    "resonance": "none",          # none | ma | vol | any | both
    "top_n": 3,
    "hold_days": 2,
    "stop_pct": 0.0,
    "take_profit_pct": 0.0,
    "initial_capital": 1000000.0,
    "exclude_st": True,
    "exclude_limit": True,
    "min_history_days": 60,
}


def _num(raw, key, lo, hi, default=None):
    v = raw.get(key, default)
    if v is None or v == "":
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise ValueError(f"{key} 必须是数字")
    if not math.isfinite(x) or x < lo or x > hi:
        raise ValueError(f"{key} 超出范围 [{lo}, {hi}]")
    return x


def validate(raw: dict, dates: list[str], index_dates: set[str]) -> dict:
    if not isinstance(raw, dict):
        raise ValueError("参数必须是 JSON 对象")
    p = dict(DEFAULTS)
    for k in ("volume_pattern", "kdj_macd", "exclude_st", "exclude_limit"):
        if k in raw:
            p[k] = bool(raw[k])
    if "exclude_limit_up" in raw:
        p["exclude_limit"] = bool(raw["exclude_limit_up"])
    p["resonance"] = str(raw.get("resonance", p["resonance"]))
    if p["resonance"] not in ("none", "ma", "vol", "any", "both"):
        raise ValueError("resonance 只能是 none/ma/vol/any/both")
    p["top_n"] = int(_num(raw, "top_n", 1, 10, p["top_n"]))
    p["hold_days"] = int(_num(raw, "hold_days", 1, 20, p["hold_days"]))
    p["cross_window"] = int(_num(raw, "cross_window", 0, 5, p["cross_window"]))
    p["stop_pct"] = float(_num(raw, "stop_pct", 0, 30, p["stop_pct"]) or 0)
    p["take_profit_pct"] = float(_num(raw, "take_profit_pct", 0, 100, p["take_profit_pct"]) or 0)
    p["initial_capital"] = float(_num(raw, "initial_capital", 100000, 100000000, p["initial_capital"]))
    p["min_history_days"] = int(_num(raw, "min_history_days", 20, 250, p["min_history_days"]))
    first, last = dates[0], dates[-1]
    idx_last = max(index_dates) if index_dates else last
    start = str(raw.get("start") or p["start"] or first)
    end = str(raw.get("end") or p["end"] or idx_last)
    if not (len(start) == 8 and start.isdigit() and len(end) == 8 and end.isdigit()):
        raise ValueError("start/end 必须是 YYYYMMDD")
    if start > end:
        raise ValueError("start 不能晚于 end")
    si = bisect.bisect_left(dates, start)
    ei = bisect.bisect_right(dates, end) - 1
    if si >= len(dates) or ei < 0 or si > ei:
        raise ValueError(f"日期不在面板覆盖内（{first} ~ {last}）")
    if ei - si > 750:
        raise ValueError("信号回测区间最长 750 个交易日")
    p["start"], p["end"] = dates[si], dates[ei]
    p["_start_idx"], p["_end_idx"] = si, ei
    p["_first"], p["_last"] = first, last
    return p


def load_index() -> dict:
    if not INDEX_CACHE.exists():
        return {}
    try:
        d = pickle.loads(INDEX_CACHE.read_bytes())
        return {str(k): float(v) for k, v in d.items()}
    except Exception as e:  # noqa: BLE001
        print(f"[sig] 指数缓存不可用（{type(e).__name__}: {e}）", file=sys.stderr)
        return {}


def _cross_up(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    out = np.zeros(a.shape, dtype=bool)
    out[1:] = (a[1:] > b[1:]) & (a[:-1] <= b[:-1])
    return out


def compute_indicators(panel: dict) -> dict:
    close = panel["close"].astype(np.float64)
    high = panel["high"].astype(np.float64)
    low = panel["low"].astype(np.float64)
    turnover = panel["turnover"].astype(np.float64)
    circ = panel["circ_mv"].astype(np.float64)
    n_d, n_c = close.shape

    # 成交量：换手率 × 流通股本；流通股本 = 流通市值 / 收盘价
    with np.errstate(invalid="ignore", divide="ignore"):
        volume = (turnover / 100.0) * (circ * 10000.0 / close)

    # high/low 的 rolling 不能用同一个 close DataFrame；分别构造
    hdf = pd.DataFrame(high)
    ldf = pd.DataFrame(low)
    low9 = ldf.rolling(9, min_periods=9).min().to_numpy()
    high9 = hdf.rolling(9, min_periods=9).max().to_numpy()
    with np.errstate(invalid="ignore", divide="ignore"):
        rsv = (close - low9) / (high9 - low9) * 100.0
    rsv = np.where(np.isfinite(rsv), np.clip(rsv, 0, 100), np.nan)

    K = np.full((n_d, n_c), np.nan, dtype=np.float64)
    D = np.full((n_d, n_c), np.nan, dtype=np.float64)
    K[0] = 50.0
    D[0] = 50.0
    for i in range(1, n_d):
        K[i] = K[i - 1]
        D[i] = D[i - 1]
        ok = np.isfinite(rsv[i])
        K[i, ok] = (2.0 / 3.0) * K[i - 1, ok] + (1.0 / 3.0) * rsv[i, ok]
        D[i, ok] = (2.0 / 3.0) * D[i - 1, ok] + (1.0 / 3.0) * K[i, ok]

    cdf = pd.DataFrame(close)
    ema12 = cdf.ewm(span=12, adjust=False, min_periods=1).mean().to_numpy()
    ema26 = cdf.ewm(span=26, adjust=False, min_periods=1).mean().to_numpy()
    dif = ema12 - ema26
    dea = pd.DataFrame(dif).ewm(span=9, adjust=False, min_periods=1).mean().to_numpy()

    ma5 = cdf.rolling(5, min_periods=5).mean().to_numpy()
    ma10 = cdf.rolling(10, min_periods=10).mean().to_numpy()
    vdf = pd.DataFrame(volume)
    vma5 = vdf.rolling(5, min_periods=5).mean().to_numpy()
    vma10 = vdf.rolling(10, min_periods=10).mean().to_numpy()

    return {
        "volume": volume,
        "kdj_cross": _cross_up(K, D),
        "macd_cross": _cross_up(dif, dea),
        "ma_cross": _cross_up(ma5, ma10),
        "vol_cross": _cross_up(vma5, vma10),
    }


def compute_signals(panel: dict, p: dict, st_keys: list[str], st_map: dict, ind: dict):
    dates = panel["dates"]
    codes = panel["codes"]
    close, pct = panel["close"], panel["pct"]
    amount = panel["amount"]
    volume = ind["volume"]
    n_d, n_c = close.shape
    si, ei = p["_start_idx"], p["_end_idx"]

    main = np.array([str(c).startswith(MAIN_BOARD_PREFIX) for c in codes], dtype=bool)
    history = np.cumsum(np.isfinite(close), axis=0)

    last_k = np.full(n_c, -1, dtype=np.int32)
    last_m = np.full(n_c, -1, dtype=np.int32)
    signals = [None] * n_d
    counts = np.zeros(n_d, dtype=np.int32)
    st_missing = 0
    total_signals = 0

    for t in range(max(si, 60), ei + 1):
        if ind["kdj_cross"][t].any():
            last_k = np.where(ind["kdj_cross"][t], t, last_k)
        if ind["macd_cross"][t].any():
            last_m = np.where(ind["macd_cross"][t], t, last_m)

        m = main & np.isfinite(close[t]) & np.isfinite(volume[t]) & (history[t] >= p["min_history_days"])
        if p["exclude_limit"]:
            m &= np.abs(pct[t]) < 9.8
        if p["exclude_st"]:
            k = bisect.bisect_right(st_keys, dates[t]) - 1
            if k < 0:
                st_missing += 1
            else:
                st = st_map[st_keys[k]]
                if st:
                    st_idx = np.array([j for j, c in enumerate(codes) if str(c) in st], dtype=np.int32)
                    if len(st_idx):
                        m[st_idx] = False

        with np.errstate(invalid="ignore"):
            if p["volume_pattern"]:
                m &= np.isfinite(volume[t - 1]) & np.isfinite(volume[t - 2])
                m &= (volume[t] > volume[t - 2]) & (volume[t - 1] < volume[t - 2])
            if p["kdj_macd"]:
                window = (np.abs(last_k - last_m) <= p["cross_window"]) & (np.maximum(last_k, last_m) == t)
                m &= window
        if p["resonance"] == "ma":
            m &= ind["ma_cross"][t]
        elif p["resonance"] == "vol":
            m &= ind["vol_cross"][t]
        elif p["resonance"] == "any":
            m &= ind["ma_cross"][t] | ind["vol_cross"][t]
        elif p["resonance"] == "both":
            m &= ind["ma_cross"][t] & ind["vol_cross"][t]

        idxs = np.nonzero(m)[0]
        counts[t] = len(idxs)
        if len(idxs):
            order = idxs[np.argsort(-amount[t][idxs], kind="stable")]
            signals[t] = [int(j) for j in order[: p["top_n"]]]
            total_signals += len(signals[t])

    return signals, counts, st_missing, total_signals


def augment_trades(trades: list, index: dict) -> tuple[list, list]:
    out = []
    excess = []
    for tr in trades:
        a = index.get(str(tr["entry_date"]))
        b = index.get(str(tr["exit_date"]))
        bench = (b / a - 1.0) * 100.0 if a and b else None
        rec = dict(tr)
        rec["benchmark_pct"] = round(bench, 2) if bench is not None else None
        if bench is not None:
            rec["excess_pct"] = round(float(tr["net_pct"]) - bench, 2)
            excess.append(float(tr["net_pct"]) - bench)
        out.append(rec)
    return out, excess


def run(raw: dict) -> dict:
    t0 = time.time()
    panel = load_panel()
    dates = panel["dates"]
    index = load_index()
    p = validate(raw, dates, set(index))
    st_keys, st_map = load_st()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        ind = compute_indicators(panel)
        signals, counts, st_missing, total_signals = compute_signals(panel, p, st_keys, st_map, ind)
        sim = simulate(panel, signals, p)
    trades, excess = augment_trades(sim["trades"], index)
    met = metrics(sim["curve"], trades, p, sim["exposure_pct"])
    bench_pct = None
    if index:
        a = index.get(p["start"])
        b = index.get(p["end"])
        if a and b:
            bench_pct = (b / a - 1.0) * 100.0
    result = {
        "ok": True,
        "kind": "signal",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "elapsed_sec": round(time.time() - t0, 1),
        "params": {k: v for k, v in p.items() if not k.startswith("_")},
        "data": {
            "panel": panel.get("source"),
            "start": p["start"],
            "end": p["end"],
            "days": len(sim["curve"]) - 1,
            "stocks": len(panel["codes"]),
            "signals_with_candidates": int(np.sum(counts[p["_start_idx"]:p["_end_idx"]] > 0)),
            "avg_candidates": round(float(np.mean(counts[p["_start_idx"]:p["_end_idx"]])), 1),
            "total_picks": total_signals,
            "index_dates": len(index),
        },
        "metrics": met,
        "benchmark": {
            "index": "000001.SH",
            "total_pct": round(bench_pct, 2) if bench_pct is not None else None,
            "avg_trade_excess_pct": round(float(np.mean(excess)), 2) if excess else None,
            "excess_win_rate_pct": round(sum(1 for x in excess if x > 0) / len(excess) * 100, 1) if excess else None,
            "n_compared": len(excess),
        },
        "equity": [],
        "monthly": monthly_returns(sim["curve"]),
        "trades": list(reversed(trades))[:60],
        "warnings": [
            "信号回测：KDJ(9,3,3)/MACD(12,26,9) 为标准公式自算，与 Tushare 可能有小数差。",
            "成交量为 换手率×流通股本 反推（面板无原始 vol）；量能形态对量纲不敏感。",
            "价格未复权；股票池为当前面板（幸存者偏差）；ST 过滤仅 2024-01 后；上市<60 日用面板历史长度近似。",
            "基准为上证收盘到收盘，与开盘成交不完全对齐；不含题材/LLM/生产闸门。",
        ],
    }
    if not p["volume_pattern"]:
        result["warnings"].append("量能形态已关闭。")
    if not p["kdj_macd"]:
        result["warnings"].append("KDJ/MACD 金叉条件已关闭。")
    if p["resonance"] == "none":
        result["warnings"].append("附加共振未启用（resonance=none）。")
    if st_missing:
        result["warnings"].append(f"{st_missing} 个交易日在 ST 数据覆盖之前，未执行 ST 过滤。")
    if not trades:
        result["warnings"].append("区间内没有产生交易，检查信号条件/日期。")
    step = max(1, math.ceil(len(sim["curve"]) / 240))
    eq = [sim["curve"][i] for i in range(0, len(sim["curve"]), step)]
    if eq and eq[-1] != sim["curve"][-1]:
        eq.append(sim["curve"][-1])
    result["equity"] = eq
    return result


def self_test() -> int:
    """用合成数据验证指标/信号函数可跑（不依赖大缓存）。"""
    n_d, n_c = 120, 3
    rng = np.random.default_rng(7)
    close = np.cumprod(1 + rng.normal(0, 0.01, (n_d, n_c)), axis=0).astype(np.float32) * 10
    high = close * 1.01
    low = close * 0.99
    panel = {
        "dates": [f"2024{(i // 28) + 1:02d}{(i % 28) + 1:02d}" for i in range(n_d)],
        "codes": ["600000.SH", "600001.SH", "600002.SH"],
        "open": close.copy(), "high": high.astype(np.float32), "low": low.astype(np.float32),
        "close": close, "pct": np.zeros((n_d, n_c), dtype=np.float32),
        "amount": np.full((n_d, n_c), 500000.0, dtype=np.float32),
        "turnover": np.full((n_d, n_c), 5.0, dtype=np.float32),
        "circ_mv": np.full((n_d, n_c), 500000.0, dtype=np.float32),
    }
    ind = compute_indicators(panel)
    assert ind["volume"].shape == (n_d, n_c)
    assert ind["kdj_cross"].shape == (n_d, n_c)
    print(json.dumps({"ok": True, "volume": bool(np.isfinite(ind["volume"]).any())}))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="信号回测（KDJ/MACD 金叉 + 量能）")
    ap.add_argument("--input")
    ap.add_argument("--output")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    if args.self_test:
        return self_test()
    if not args.input or not args.output:
        print("需要 --input 与 --output", file=sys.stderr)
        return 2
    try:
        raw = json.loads(Path(args.input).read_text(encoding="utf-8"))
        result = run(raw)
        code = 0
    except Exception as e:  # noqa: BLE001
        result = {"ok": False, "error": f"{type(e).__name__}: {e}"}
        code = 2
    Path(args.output).write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    if code:
        print("[sig] " + result["error"], file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
