#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""条件回测：用户给定技术面条件，在本地日线面板上做槽位组合回测。

定位
----
这是**条件研究**，不是生产策略回测：
  · 股票池 = 主板（或全市场）日线，按用户条件过滤；
  · 不含题材发现、LLM 舆情、题材闸门、Ridge 排序；
  · 价格未复权，ST 过滤只覆盖 2024-01 之后，存在幸存者偏差。
结果只回答「这组条件历史上如何」，不能直接等同于每日推荐。

模型
----
  T 日收盘算信号 → T+1 开盘买入 → 持有 H 个交易日 → 开盘卖出；
  盘中收盘触及止损/止盈则当日收盘卖出（跳空则开盘卖）；
  最多同时持有 top_n 只，等权目标仓位 = 当前权益 / top_n；
  真实费率：佣金（最低 5 元）、印花税、沪市过户费、双边滑点。

用法
----
  E:/anaconda3/python.exe scripts/backtest_conditions.py --input in.json --output out.json
  E:/anaconda3/python.exe scripts/backtest_conditions.py --self-test
"""
from __future__ import annotations

import argparse
import bisect
import json
import math
import pickle
import re
import sys
import time
import warnings as _warnings
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config import fees as F  # noqa: E402
from config.settings import MAIN_BOARD_PREFIX  # noqa: E402

CACHE_DIR = ROOT / "data" / "backtest" / "cache"
PANEL_CACHE = CACHE_DIR / "qd_cond_panel_v2.pkl"
ST_CACHE = CACHE_DIR / "st_monthly.pkl"

RANK_KEYS = {
    "c_all3": "c_all3（贴均线 + 20日均额 + 放量，越小越好）",
    "ma20_dist": "距 MA20 绝对值（越小越好）",
    "mom20": "20 日涨幅（越大越好）",
    "amount": "当日成交额（越大越好）",
    "vol_ratio": "量比（越大越好）",
    "turnover": "换手率（越小越好）",
}

DEFAULTS = {
    "start": "20250101",
    "end": "",
    "universe": "main",
    "exclude_st": True,
    "exclude_limit_up": True,
    "min_price": None,
    "max_price": None,
    "min_pct": None,
    "max_pct": None,
    "min_amount_yi": 2.0,
    "max_amount_yi": None,
    "min_turnover": 2.0,
    "max_turnover": 15.0,
    "min_circ_mv_yi": 30.0,
    "max_circ_mv_yi": None,
    "min_mom20": None,
    "max_mom20": 20.0,
    "min_dist_ma20": -3.0,
    "max_dist_ma20": None,
    "min_vol_ratio": 1.2,
    "max_vol_ratio": None,
    "rank_by": "c_all3",
    "top_n": 3,
    "hold_days": 3,
    "stop_pct": 8.0,
    "take_profit_pct": 0.0,
    "initial_capital": 1000000.0,
}

BOUNDS = {
    "min_price": (0.0, 10000.0),
    "max_price": (0.0, 10000.0),
    "min_pct": (-30.0, 30.0),
    "max_pct": (-30.0, 30.0),
    "min_amount_yi": (0.0, 10000.0),
    "max_amount_yi": (0.0, 10000.0),
    "min_turnover": (0.0, 100.0),
    "max_turnover": (0.0, 100.0),
    "min_circ_mv_yi": (0.0, 100000.0),
    "max_circ_mv_yi": (0.0, 100000.0),
    "min_mom20": (-100.0, 500.0),
    "max_mom20": (-100.0, 500.0),
    "min_dist_ma20": (-100.0, 100.0),
    "max_dist_ma20": (-100.0, 100.0),
    "min_vol_ratio": (0.0, 20.0),
    "max_vol_ratio": (0.0, 20.0),
    "top_n": (1, 10),
    "hold_days": (1, 20),
    "stop_pct": (0.0, 30.0),
    "take_profit_pct": (0.0, 100.0),
    "initial_capital": (100000.0, 100000000.0),
}


def _panel_file() -> Path:
    """选覆盖最长的最新 marketx 面板（结束日最新，起始日最早）。"""
    best = None
    for p in CACHE_DIR.glob("marketx_*.pkl"):
        m = re.match(r"marketx_(\d{8})_(\d{8})\.pkl$", p.name)
        if not m:
            continue
        key = (m.group(2), -int(m.group(1)))
        if best is None or key > best[0]:
            best = (key, p)
    if best is None:
        raise RuntimeError("找不到 data/backtest/cache/marketx_*.pkl，无法回测")
    return best[1]


def _build_cache(src: Path) -> dict:
    print(f"[bt] 首次构建面板缓存（{src.name}，约 1-2 分钟）…", file=sys.stderr)
    panel = pickle.loads(src.read_bytes())
    dates = sorted(str(d) for d in panel)
    codes = sorted({str(c) for d in dates for c in (panel[d] or {})})
    idx = {c: i for i, c in enumerate(codes)}
    n_d, n_c = len(dates), len(codes)
    fields = {"open": "open", "high": "high", "low": "low", "close": "close",
              "pct": "pct_chg", "amount": "amount", "turnover": "turnover_rate",
              "circ_mv": "circ_mv"}
    out = {k: np.full((n_d, n_c), np.nan, dtype=np.float32) for k in fields}
    for i, d in enumerate(dates):
        for c, v in (panel[d] or {}).items():
            j = idx.get(str(c))
            if j is None:
                continue
            for k, src_key in fields.items():
                val = v.get(src_key)
                if val is not None:
                    out[k][i, j] = float(val)
        if i and i % 200 == 0:
            print(f"[bt] 面板 {i}/{n_d}", file=sys.stderr)
    payload = {
        "source": src.name,
        "source_mtime": int(src.stat().st_mtime),
        "built_at": datetime.now().isoformat(timespec="seconds"),
        "dates": dates,
        "codes": codes,
        **out,
    }
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    PANEL_CACHE.write_bytes(pickle.dumps(payload, protocol=pickle.HIGHEST_PROTOCOL))
    print(f"[bt] 面板缓存已写：{PANEL_CACHE}（{PANEL_CACHE.stat().st_size/1e6:.0f} MB）", file=sys.stderr)
    return payload


def load_panel() -> dict:
    src = _panel_file()
    if PANEL_CACHE.exists():
        try:
            cached = pickle.loads(PANEL_CACHE.read_bytes())
            if (cached.get("source") == src.name
                    and int(cached.get("source_mtime") or 0) == int(src.stat().st_mtime)):
                return cached
        except Exception as e:  # noqa: BLE001
            print(f"[bt] 面板缓存不可用（{type(e).__name__}: {e}），重建", file=sys.stderr)
    return _build_cache(src)


def load_st() -> tuple[list[str], dict]:
    try:
        data = pickle.loads(ST_CACHE.read_bytes())
    except Exception:  # noqa: BLE001
        return [], {}
    return sorted(data), data


def _num(raw, key, default):
    v = raw.get(key, default)
    if v is None or v == "":
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise ValueError(f"{key} 必须是数字")
    if not math.isfinite(x):
        raise ValueError(f"{key} 必须是有限数字")
    lo, hi = BOUNDS[key]
    if x < lo or x > hi:
        raise ValueError(f"{key} 超出范围 [{lo}, {hi}]")
    return x


def validate(raw: dict, dates: list[str]) -> dict:
    if not isinstance(raw, dict):
        raise ValueError("参数必须是 JSON 对象")
    p = dict(DEFAULTS)
    for k in DEFAULTS:
        if k in raw:
            p[k] = raw[k]

    for k in ("min_price", "max_price", "min_pct", "max_pct", "min_amount_yi",
              "max_amount_yi", "min_turnover", "max_turnover", "min_circ_mv_yi",
              "max_circ_mv_yi", "min_mom20", "max_mom20", "min_dist_ma20",
              "max_dist_ma20", "min_vol_ratio", "max_vol_ratio", "initial_capital"):
        p[k] = _num(raw, k, p[k]) if k in raw else p[k]

    p["top_n"] = int(_num({**p, "top_n": raw.get("top_n", p["top_n"])}, "top_n", p["top_n"]))
    p["hold_days"] = int(_num({**p, "hold_days": raw.get("hold_days", p["hold_days"])},
                              "hold_days", p["hold_days"]))
    p["stop_pct"] = float(_num({**p, "stop_pct": raw.get("stop_pct", p["stop_pct"])},
                               "stop_pct", p["stop_pct"]))
    p["take_profit_pct"] = float(_num({**p, "take_profit_pct": raw.get("take_profit_pct",
                                                                      p["take_profit_pct"])},
                                      "take_profit_pct", p["take_profit_pct"]))
    p["initial_capital"] = float(p["initial_capital"])

    p["universe"] = str(raw.get("universe", p["universe"]))
    if p["universe"] not in ("main", "all"):
        raise ValueError("universe 只能是 main 或 all")
    p["rank_by"] = str(raw.get("rank_by", p["rank_by"]))
    if p["rank_by"] not in RANK_KEYS:
        raise ValueError("rank_by 不在允许列表：" + ", ".join(RANK_KEYS))
    for k in ("exclude_st", "exclude_limit_up"):
        p[k] = bool(raw.get(k, p[k]))

    first, last = dates[0], dates[-1]
    start = str(raw.get("start") or p["start"] or first)
    end = str(raw.get("end") or p["end"] or last)
    if not re.fullmatch(r"\d{8}", start) or not re.fullmatch(r"\d{8}", end):
        raise ValueError("start/end 必须是 YYYYMMDD")
    if start > end:
        raise ValueError("start 不能晚于 end")
    si = bisect.bisect_left(dates, start)
    ei = bisect.bisect_right(dates, end) - 1
    if si >= len(dates) or ei < 0 or si > ei:
        raise ValueError(f"日期区间不在面板覆盖内（{first} ~ {last}）")
    if ei - si > 1300:
        raise ValueError("回测区间最长 1300 个交易日")
    p["start"], p["end"] = dates[si], dates[ei]
    p["_start_idx"], p["_end_idx"] = si, ei
    p["_first"] = first
    p["_last"] = last

    for lo, hi in (("min_price", "max_price"), ("min_pct", "max_pct"),
                   ("min_amount_yi", "max_amount_yi"), ("min_turnover", "max_turnover"),
                   ("min_circ_mv_yi", "max_circ_mv_yi"), ("min_mom20", "max_mom20"),
                   ("min_dist_ma20", "max_dist_ma20")):
        if p[lo] is not None and p[hi] is not None and p[lo] > p[hi]:
            raise ValueError(f"{lo} 不能大于 {hi}")
    return p



NUMERIC_FIELDS = (
    "min_price", "max_price", "min_pct", "max_pct",
    "min_amount_yi", "max_amount_yi", "min_turnover", "max_turnover",
    "min_circ_mv_yi", "max_circ_mv_yi", "min_mom20", "max_mom20",
    "min_dist_ma20", "max_dist_ma20", "min_vol_ratio", "max_vol_ratio",
    "stop_pct", "take_profit_pct", "initial_capital",
)


def validate_fields(raw: dict) -> dict:
    """校验 LLM 解析出的条件片段（不加载面板、不补默认值）。

    只返回用户/模型明确给出的字段；未知字段由调用方记为 warning。
    """
    if not isinstance(raw, dict):
        raise ValueError("conditions 必须是 JSON 对象")
    out: dict = {}
    for k in NUMERIC_FIELDS:
        if k in raw and raw[k] not in (None, ""):
            out[k] = _num(raw, k, DEFAULTS.get(k))
    for k in ("top_n", "hold_days"):
        if k in raw and raw[k] not in (None, ""):
            v = _num(raw, k, DEFAULTS[k])
            if v is None or int(v) != v:
                raise ValueError(f"{k} 必须是整数")
            out[k] = int(v)
    for k in ("start", "end"):
        if k in raw and raw[k] not in (None, ""):
            s = str(raw[k])
            if not re.fullmatch(r"\d{8}", s):
                raise ValueError(f"{k} 必须是 YYYYMMDD")
            out[k] = s
    if "universe" in raw:
        u = str(raw["universe"])
        if u not in ("main", "all"):
            raise ValueError("universe 只能是 main 或 all")
        out["universe"] = u
    if "rank_by" in raw:
        r = str(raw["rank_by"])
        if r not in RANK_KEYS:
            raise ValueError("rank_by 不在允许列表")
        out["rank_by"] = r
    for k in ("exclude_st", "exclude_limit_up"):
        if k in raw:
            out[k] = bool(raw[k])
    for lo, hi in (("min_price", "max_price"), ("min_pct", "max_pct"),
                   ("min_amount_yi", "max_amount_yi"), ("min_turnover", "max_turnover"),
                   ("min_circ_mv_yi", "max_circ_mv_yi"), ("min_mom20", "max_mom20"),
                   ("min_dist_ma20", "max_dist_ma20"), ("min_vol_ratio", "max_vol_ratio")):
        if out.get(lo) is not None and out.get(hi) is not None and out[lo] > out[hi]:
            raise ValueError(f"{lo} 不能大于 {hi}")
    return out

def _pct_rank(vals: np.ndarray) -> np.ndarray:
    n = len(vals)
    if n <= 1:
        return np.full(n, 0.5, dtype=np.float64)
    order = np.argsort(vals, kind="stable")
    out = np.empty(n, dtype=np.float64)
    out[order] = np.arange(n, dtype=np.float64) / (n - 1)
    return out


def _between(mask, vals, lo, hi):
    ok = np.isfinite(vals)
    if lo is not None:
        ok &= vals >= lo
    if hi is not None:
        ok &= vals <= hi
    return mask & ok


def compute_signals(panel: dict, p: dict, st_keys: list[str], st_map: dict, detail_idx: int | None = None):
    dates = panel["dates"]
    codes = panel["codes"]
    close, pct = panel["close"], panel["pct"]
    amount, turnover, circ = panel["amount"], panel["turnover"], panel["circ_mv"]
    n_d, n_c = close.shape
    si, ei = p["_start_idx"], p["_end_idx"]

    main_mask = np.array([str(c).startswith(MAIN_BOARD_PREFIX) for c in codes], dtype=bool)
    if p["universe"] == "all":
        universe = np.ones(n_c, dtype=bool)
    else:
        universe = main_mask

    limit_thr = np.full(n_c, 9.5, dtype=np.float32)
    for j, c in enumerate(codes):
        s = str(c)
        if s.startswith(("300", "301", "688", "689")):
            limit_thr[j] = 19.5
        elif s.startswith(("8", "4", "9")):
            limit_thr[j] = 29.5

    signals = [None] * n_d
    counts = np.zeros(n_d, dtype=np.int32)
    details: list[dict] = []
    st_missing = 0
    first_loop = max(si, 20)
    for i in range(first_loop, ei + 1):
        with np.errstate(invalid="ignore", divide="ignore"):
            ma20 = np.nanmean(close[i - 19:i + 1], axis=0)
            dist = (close[i] / ma20 - 1.0) * 100.0
            mom20 = (close[i] / close[i - 20] - 1.0) * 100.0
            amt5 = np.nanmean(amount[i - 5:i], axis=0)
            vol_ratio = amount[i] / amt5
            amount20 = np.nanmean(amount[i - 20:i], axis=0)
        m = universe & np.isfinite(close[i]) & np.isfinite(ma20)
        m = _between(m, close[i], p["min_price"], p["max_price"])
        m = _between(m, pct[i], p["min_pct"], p["max_pct"])
        m = _between(m, amount[i] / 1e5, p["min_amount_yi"], p["max_amount_yi"])
        m = _between(m, turnover[i], p["min_turnover"], p["max_turnover"])
        m = _between(m, circ[i] / 1e4, p["min_circ_mv_yi"], p["max_circ_mv_yi"])
        m = _between(m, mom20, p["min_mom20"], p["max_mom20"])
        m = _between(m, dist, p["min_dist_ma20"], p["max_dist_ma20"])
        m = _between(m, vol_ratio, p["min_vol_ratio"], p["max_vol_ratio"])
        if p["exclude_limit_up"]:
            m &= pct[i] < limit_thr
        if p["exclude_st"]:
            k = bisect.bisect_right(st_keys, dates[i]) - 1
            if k < 0:
                st_missing += 1
            else:
                st_set = st_map[st_keys[k]]
                if st_set:
                    st_idx = np.array([j for j, c in enumerate(codes) if str(c) in st_set], dtype=np.int32)
                    if len(st_idx):
                        m[st_idx] = False

        idxs = np.nonzero(m)[0]
        counts[i] = len(idxs)
        if len(idxs) == 0:
            continue
        if p["rank_by"] == "c_all3":
            score = (_pct_rank(np.abs(dist[idxs]))
                     + _pct_rank(-amount20[idxs])
                     + _pct_rank(-vol_ratio[idxs])) / 3.0
            order = idxs[np.argsort(score, kind="stable")]
        elif p["rank_by"] == "ma20_dist":
            order = idxs[np.argsort(np.abs(dist[idxs]), kind="stable")]
        elif p["rank_by"] == "mom20":
            order = idxs[np.argsort(-mom20[idxs], kind="stable")]
        elif p["rank_by"] == "amount":
            order = idxs[np.argsort(-amount[i][idxs], kind="stable")]
        elif p["rank_by"] == "vol_ratio":
            order = idxs[np.argsort(-vol_ratio[idxs], kind="stable")]
        else:
            order = idxs[np.argsort(turnover[i][idxs], kind="stable")]
        signals[i] = [int(j) for j in order[: p["top_n"]]]
        if i == detail_idx:
            for rank_pos, j in enumerate(order[:200]):
                details.append({
                    "ts_code": codes[j],
                    "close": round(float(close[i, j]), 3),
                    "pct_chg": round(float(pct[i, j]), 2),
                    "amount_yi": round(float(amount[i, j]) / 1e5, 2),
                    "turnover": round(float(turnover[i, j]), 2),
                    "circ_mv_yi": round(float(circ[i, j]) / 1e4, 1),
                    "mom20": round(float(mom20[j]), 2),
                    "dist_ma20": round(float(dist[j]), 2),
                    "vol_ratio": round(float(vol_ratio[j]), 2),
                    "rank": rank_pos + 1,
                })
    return signals, counts, st_missing, details


def simulate(panel: dict, signals: list, p: dict):
    dates = panel["dates"]
    codes = panel["codes"]
    open_, close = panel["open"], panel["close"]
    si, ei = p["_start_idx"], p["_end_idx"]
    top_n = p["top_n"]
    hold = p["hold_days"]
    stop_pct = p["stop_pct"]
    tp_pct = p["take_profit_pct"]
    cash = float(p["initial_capital"])
    positions = []
    trades = []
    curve = [{"date": dates[si], "equity": cash}]
    exposure = []

    def sell(pos, price, date_s, reason):
        nonlocal cash
        gross = pos["shares"] * float(price)
        proceeds = F.sell_cash(gross, pos["code"])
        cash += proceeds
        ret = (proceeds - pos["cost"]) / pos["cost"] * 100.0 if pos["cost"] else 0.0
        trades.append({
            "code": pos["code"], "entry_date": pos["entry_date"], "exit_date": date_s,
            "entry": round(pos["entry"], 3), "exit": round(float(price), 3),
            "net_pct": round(ret, 2), "reason": reason, "held": pos["held"] + 1,
        })

    for t in range(si + 1, ei + 1):
        # 1) 开盘退出：到期 / 跳空触发止损止盈
        for pos in list(positions):
            j = pos["j"]
            op = float(open_[t, j])
            if not math.isfinite(op):
                continue
            reason = None
            if t >= pos["entry_i"] + hold:
                reason = "时间"
            elif stop_pct > 0 and op <= pos["stop"]:
                reason = "止损"
            elif tp_pct > 0 and op >= pos["tp"]:
                reason = "止盈"
            if reason:
                sell(pos, op, dates[t], reason + "(开盘)")
                positions.remove(pos)

        # 2) 开盘估值
        held_val = 0.0
        for pos in positions:
            j = pos["j"]
            px = float(open_[t, j])
            if not math.isfinite(px):
                px = pos["last"]
            held_val += pos["shares"] * px
        equity_open = cash + held_val

        # 3) 开盘买入（信号来自上一交易日）
        sig = signals[t - 1] if t - 1 < len(signals) else None
        if sig:
            for j in sig:
                if len(positions) >= top_n:
                    break
                px = float(open_[t, j])
                if not math.isfinite(px) or px <= 0:
                    continue
                target = equity_open / top_n
                amount = min(target, cash)
                if amount < 1000:
                    break
                cost = 0.0
                for _ in range(8):
                    cost = F.buy_cash(amount, codes[j])
                    if cost <= cash + 1e-6:
                        break
                    amount *= 0.95
                if amount < 1000 or cost > cash + 1e-6:
                    continue
                shares = amount / px
                cash -= cost
                positions.append({
                    "j": j, "code": codes[j], "shares": shares, "entry": px,
                    "entry_i": t, "entry_date": dates[t], "cost": cost,
                    "stop": px * (1 - stop_pct / 100.0) if stop_pct > 0 else None,
                    "tp": px * (1 + tp_pct / 100.0) if tp_pct > 0 else None,
                    "last": px, "held": 0,
                })

        # 4) 收盘触发止损/止盈
        for pos in list(positions):
            j = pos["j"]
            cl = float(close[t, j])
            if not math.isfinite(cl):
                continue
            pos["last"] = cl
            pos["held"] = t - pos["entry_i"]
            if stop_pct > 0 and cl <= pos["stop"]:
                sell(pos, cl, dates[t], "止损(收盘)")
                positions.remove(pos)
            elif tp_pct > 0 and cl >= pos["tp"]:
                sell(pos, cl, dates[t], "止盈(收盘)")
                positions.remove(pos)

        # 5) 收盘估值
        eq = cash
        for pos in positions:
            j = pos["j"]
            cl = float(close[t, j])
            if not math.isfinite(cl):
                cl = pos["last"]
            else:
                pos["last"] = cl
                pos["held"] = t - pos["entry_i"]
            eq += pos["shares"] * cl
        curve.append({"date": dates[t], "equity": round(eq, 2)})
        exposure.append((eq - cash) / eq if eq > 0 else 0.0)

    return {"curve": curve, "trades": trades, "open_positions": len(positions),
            "exposure_pct": round(float(np.mean(exposure)) * 100.0, 2) if exposure else 0.0}


def metrics(curve: list, trades: list, p: dict, exposure_pct: float):
    eq = np.array([x["equity"] for x in curve], dtype=np.float64)
    if len(eq) < 2:
        return {}
    rets = np.diff(eq) / eq[:-1]
    total = eq[-1] / eq[0] - 1.0
    n = len(eq) - 1
    cagr = (eq[-1] / eq[0]) ** (252.0 / n) - 1.0 if n > 0 and eq[0] > 0 else 0.0
    peak = np.maximum.accumulate(eq)
    dd = eq / peak - 1.0
    mdd = float(dd.min())
    vol = float(np.std(rets, ddof=1) * math.sqrt(252)) if len(rets) > 1 else 0.0
    sharpe = float(np.mean(rets) / np.std(rets, ddof=1) * math.sqrt(252)) if len(rets) > 1 and np.std(rets, ddof=1) > 0 else 0.0
    nets = [x["net_pct"] / 100.0 for x in trades]
    wins = [x for x in nets if x > 0]
    losses = [x for x in nets if x < 0]
    gains = sum(wins)
    loss = -sum(losses)
    return {
        "total_return_pct": round(total * 100, 2),
        "cagr_pct": round(cagr * 100, 2),
        "mdd_pct": round(mdd * 100, 2),
        "vol_pct": round(vol * 100, 2),
        "sharpe": round(sharpe, 2),
        "win_rate_pct": round(len(wins) / len(nets) * 100, 1) if nets else None,
        "avg_trade_pct": round(float(np.mean(nets)) * 100, 2) if nets else None,
        "profit_factor": round(gains / loss, 2) if loss > 0 else None,
        "n_trades": len(trades),
        "avg_hold_days": round(float(np.mean([x["held"] for x in trades])), 1) if trades else None,
        "exposure_pct": exposure_pct,
        "start_equity": round(float(eq[0]), 2),
        "end_equity": round(float(eq[-1]), 2),
    }


def monthly_returns(curve: list):
    out = []
    last = None
    for x in curve:
        m = x["date"][:6]
        if last is None or m != last["month"]:
            if last is not None:
                out.append({"month": last["month"], "ret_pct": round((last["eq"] / last["start"] - 1) * 100, 2)})
            last = {"month": m, "start": x["equity"], "eq": x["equity"]}
        else:
            last["eq"] = x["equity"]
    if last is not None:
        out.append({"month": last["month"], "ret_pct": round((last["eq"] / last["start"] - 1) * 100, 2)})
    return out


def run(raw: dict) -> dict:
    t0 = time.time()
    panel = load_panel()
    dates = panel["dates"]
    p = validate(raw, dates)
    st_keys, st_map = load_st()
    with _warnings.catch_warnings():
        _warnings.simplefilter("ignore", RuntimeWarning)
        signals, counts, st_missing, _details = compute_signals(panel, p, st_keys, st_map)
    sim = simulate(panel, signals, p)
    met = metrics(sim["curve"], sim["trades"], p, sim["exposure_pct"])
    warnings = [
        "条件回测：不含题材/LLM/题材闸门/Ridge，不是生产每日推荐的回测。",
        "价格未复权：除权除息日会有跳变；短持有影响较小，长区间需谨慎。",
        "股票池是当前面板，存在幸存者偏差；ST 过滤只覆盖 2024-01 之后。",
        "涨停剔除：主板 9.5%、创业/科创 19.5%、北交 29.5%。",
    ]
    if st_missing:
        warnings.append(f"{st_missing} 个交易日在 ST 数据覆盖之前，未执行 ST 过滤。")
    if p["universe"] == "all":
        warnings.append("全市场包含创业板/科创板/北交所，波动与容量与主板不同。")
    if not sim["trades"]:
        warnings.append("区间内没有产生交易，检查条件是否过严或日期是否太短。")
    if sim["open_positions"]:
        warnings.append(f"回测结束仍有 {sim['open_positions']} 个持仓未平仓（按最后收盘价计入净值）。")

    step = max(1, math.ceil(len(sim["curve"]) / 240))
    equity = [sim["curve"][i] for i in range(0, len(sim["curve"]), step)]
    if equity and equity[-1] != sim["curve"][-1]:
        equity.append(sim["curve"][-1])
    trades = list(reversed(sim["trades"]))[:60]
    return {
        "ok": True,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "elapsed_sec": round(time.time() - t0, 1),
        "params": {k: v for k, v in p.items() if not k.startswith("_")},
        "data": {
            "panel": panel.get("source"),
            "panel_built_at": panel.get("built_at"),
            "first_date": p["_first"],
            "last_date": p["_last"],
            "start": p["start"],
            "end": p["end"],
            "days": len(sim["curve"]) - 1,
            "stocks": len(panel["codes"]),
            "signals_with_candidates": int(np.sum(counts[p["_start_idx"]:p["_end_idx"]] > 0)),
            "avg_candidates": round(float(np.mean(counts[p["_start_idx"]:p["_end_idx"]])), 1),
            "universe": p["universe"],
        },
        "metrics": met,
        "equity": equity,
        "monthly": monthly_returns(sim["curve"]),
        "trades": trades,
        "warnings": warnings,
    }


def self_test() -> int:
    """最小面板自测：不依赖大缓存，验证验证器与槽位回测能跑通。"""
    dates = [f"202501{d:02d}" for d in range(1, 31)]
    codes = ["600000.SH", "600001.SH"]
    n_d, n_c = len(dates), len(codes)
    close = np.array([[10.0 + i * 0.1, 20.0] for i in range(n_d)], dtype=np.float32)
    open_ = close.copy()
    pct = np.zeros((n_d, n_c), dtype=np.float32)
    amount = np.full((n_d, n_c), 500000.0, dtype=np.float32)
    turnover = np.full((n_d, n_c), 5.0, dtype=np.float32)
    circ = np.full((n_d, n_c), 500000.0, dtype=np.float32)
    panel = {"dates": dates, "codes": codes, "close": close, "open": open_,
             "pct": pct, "amount": amount, "turnover": turnover, "circ_mv": circ}
    raw = {"start": dates[0], "end": dates[-1], "min_amount_yi": 0, "min_turnover": 0,
           "min_circ_mv_yi": 0, "min_vol_ratio": 0, "max_mom20": 100,
           "min_dist_ma20": -100, "top_n": 2, "hold_days": 1}
    p = validate(raw, dates)
    signals, _, _, _ = compute_signals(panel, p, [], {})
    assert any(signals), "自测没有产生信号"
    sim = simulate(panel, signals, p)
    assert sim["curve"], "自测没有净值曲线"
    print(json.dumps({"ok": True, "trades": len(sim["trades"]), "curve": len(sim["curve"])},
                     ensure_ascii=False))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="条件回测（技术面槽位组合）")
    ap.add_argument("--input", help="参数 JSON 路径")
    ap.add_argument("--output", help="结果 JSON 路径")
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
        print("[bt] " + result["error"], file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
