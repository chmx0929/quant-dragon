#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""右侧候选（第二链路，2026-11-30）：与低吸并行，每天最多 1 只。

规则（T 日收盘，全部来自价量，不看舆情）：
  · 总市值 >= 100 亿
  · close > MA5 > MA10 > MA20，且 MA20 上行（vs 5 日前）
  · close > MA25 且 MA25 上行（周线多头）
  · 当日涨幅 2%~9.5%（右侧启动，不追涨停）
  · 成交额 > 1.3 × 前 5 日均额，且 > 2 亿
选股：成交额放大倍数最大的一只。
回测（2025-2026，hold 1，VWAP + 10:30 破位不买）：283 笔、相对胜率 64.3%、单笔 +1.71%。

用法：
    from engine.right_side import pick
    cand = pick("20261127")   # -> dict | None
"""
from __future__ import annotations

import pickle
import re
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

MIN_MV = 1e10          # 100 亿元
MIN_AMOUNT = 2e8       # 2 亿元
VOL_MULT = 1.3
PCT_LO, PCT_HI = 2.0, 9.5


def _latest(glob_pat: str):
    cands = []
    for p in (ROOT / "data" / "backtest" / "cache").glob(glob_pat):
        parts = p.stem.split("_")
        if len(parts) == 3:
            cands.append(((parts[2], parts[1]), p))
    return max(cands)[1] if cands else None


def _basic_panel():
    best = None
    for p in (ROOT / "data" / "alt").glob("basic_*.pkl"):
        m = re.fullmatch(r"basic_(\d{8})-(\d{8})\.pkl", p.name)
        if m and (best is None or m.group(2) > best[0]):
            best = (m.group(2), p)
    return pickle.loads(best[1].read_bytes()) if best else {}


def pick(as_of: str) -> dict | None:
    """返回当日右侧首选：{code, name, mv_yi, amt_ratio, pct, entry_rule}；无信号返回 None。"""
    try:
        mk = _latest("marketx_*.pkl")
        if mk is None:
            return None
        mkt = {str(k): v for k, v in pickle.loads(mk.read_bytes()).items()}
        days = sorted(mkt)
        d = str(as_of)
        if d not in mkt:
            return None
        i = days.index(d)
        if i < 30:
            return None
        basic = _basic_panel()
        bd = basic.get(d) or {}
        best = None
        for code, bar in (mkt.get(d) or {}).items():
            b = bd.get(code) or {}
            mv = float(b.get("total_mv") or 0) * 1e4
            if mv < MIN_MV:
                continue
            try:
                pct = float(bar.get("pct_chg") or 0)
            except (TypeError, ValueError):
                continue
            if not (PCT_LO < pct < PCT_HI):
                continue
            closes = []
            ok = True
            for k in range(i - 29, i + 1):
                q = (mkt.get(days[k]) or {}).get(code)
                if not q:
                    ok = False
                    break
                closes.append(float(q["close"]))
            if not ok:
                continue
            ma5, ma10, ma20 = np.mean(closes[-5:]), np.mean(closes[-10:]), np.mean(closes[-20:])
            ma20p = np.mean(closes[-25:-5])
            ma25, ma25p = np.mean(closes[-25:]), np.mean(closes[-30:-5])
            if not (closes[-1] > ma5 > ma10 > ma20 and ma20 > ma20p):
                continue
            if not (closes[-1] > ma25 and ma25 > ma25p):
                continue
            amts = [float(((mkt.get(days[k]) or {}).get(code) or {}).get("amount") or 0) * 1000.0
                    for k in range(i - 5, i)]
            a_today = float(bar.get("amount") or 0) * 1000.0
            if not amts or a_today <= VOL_MULT * np.mean(amts) or a_today <= MIN_AMOUNT:
                continue
            ratio = a_today / max(np.mean(amts), 1e-9)
            if best is None or ratio > best["amt_ratio"]:
                best = {"code": code, "mv_yi": round(mv / 1e8, 1), "amt_ratio": round(ratio, 2),
                        "pct": round(pct, 2)}
        if best is None:
            return None
        best["entry_rule"] = "10:30 前回踩 VWAP 买入；10:30 若跌破开盘价 1% 则放弃"
        try:
            from scripts.backtest_ab_tx import _pro
            pro = _pro()
            nm = pro.stock_basic(exchange="", list_status="L", fields="ts_code,name")
            mp = {str(r["ts_code"]): str(r["name"]) for _, r in nm.iterrows()}
            best["name"] = mp.get(best["code"], best["code"])
        except Exception:  # noqa: BLE001
            best["name"] = best["code"]
        return best
    except Exception as e:  # noqa: BLE001
        print(f"[right_side] 不可用：{type(e).__name__}", file=sys.stderr)
        return None
