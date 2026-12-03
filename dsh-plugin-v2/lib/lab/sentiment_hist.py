#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""重建「市场情绪温度分」的历史序列（PIT），只用于插件侧的实验。

为什么要重建：插件里的温度分是前端实时算的（东财涨停池 + 涨跌家数，只保留
当天/最近几天），没有历史。要检验「情绪高放宽买点 / 情绪差收紧买点」有没有用，
必须先在本地行情缓存上把同一套口径重算成日频序列。

口径与前端 sentiment.js 对齐：
  宽度   = 上涨 / (上涨 + 下跌)               映射 [0.30, 0.70]  权重 40%
  涨停   = 收盘封涨停家数                     映射 [10, 110]     权重 25%
  封板率 = 涨停 / (涨停 + 炸板)               映射 [0.35, 0.90]  权重 20%
  最高板 = 当日最高连板数                     映射 [1, 8]        权重 15%

本地缓存只能近似东财池子：
  · 涨停价按 主板10% / 创业板·科创板20% / 北交所30% / ST 5% 推算（四舍五入到分）
  · 炸板 = 盘中最高触及涨停价但收盘没封住
  · 连板 = 连续涨停天数（停牌/缺数据则断）
  · 涨跌家数取全市场有 pct_chg 的股票
输出：lib/lab/sentiment_hist.json  [{date, up, down, flat, limitUp, limitDown, broken, maxBoard, sealRate, score}]
"""
from __future__ import annotations

import json
import pickle
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]  # E:/quant-dragon
CACHE = ROOT / "data" / "backtest" / "cache"
OUT = Path(__file__).resolve().parent / "sentiment_hist.json"
META = CACHE / "pit_stock_meta.pkl"


def limit_rate(code: str, name: str) -> float:
    n = code.split(".")[0]
    st = ("ST" in name) or ("st" in name)
    if n.startswith(("688", "689", "300", "301")):
        return 0.20
    if n.startswith(("4", "8", "92")):
        return 0.30
    return 0.05 if st else 0.10


def clamp(v: float, lo: float, hi: float) -> float:
    return min(100.0, max(0.0, (v - lo) / (hi - lo) * 100.0))


def score_of(up: int, down: int, limit_up: int, broken: int, max_board: int) -> int:
    parts = []
    if up + down > 0:
        parts.append((clamp(up / (up + down), 0.30, 0.70), 0.40))
    parts.append((clamp(limit_up, 10, 110), 0.25))
    if limit_up + broken > 0:
        parts.append((clamp(limit_up / (limit_up + broken), 0.35, 0.90), 0.20))
    if max_board > 0:
        parts.append((clamp(max_board, 1, 8), 0.15))
    w = sum(p[1] for p in parts)
    return int(round(sum(p[0] * p[1] for p in parts) / w))


def main() -> int:
    mkt_path = sorted(CACHE.glob("marketx_20220104_*.pkl"))[-1]
    print(f"[senti] loading {mkt_path.name}", flush=True)
    mkt = pickle.loads(mkt_path.read_bytes())
    meta = {}
    try:
        meta = pickle.loads(META.read_bytes()).get("stocks") or {}
    except Exception:
        pass
    days = sorted(mkt)
    streak: dict[str, int] = {}
    rows = []
    for d in days:
        day = mkt[d]
        up = down = flat = 0
        limit_up = limit_down = broken = 0
        max_board = 0
        new_streak: dict[str, int] = {}
        for code, q in day.items():
            pc = q.get("close")
            pre = q.get("pre_close")
            if pc is None or pre is None or pre <= 0:
                continue
            pct = q.get("pct_chg")
            if pct is None:
                pct = (pc / pre - 1.0) * 100.0
            if pct > 0:
                up += 1
            elif pct < 0:
                down += 1
            else:
                flat += 1
            nm = (meta.get(code) or {}).get("name") or ""
            rate = limit_rate(code, nm)
            li = round(pre * (1 + rate), 2)
            hi = q.get("high")
            if pc >= li - 0.001:
                limit_up += 1
                s = streak.get(code, 0) + 1
                new_streak[code] = s
                if s > max_board:
                    max_board = s
            elif hi is not None and hi >= li - 0.001:
                broken += 1
            if pct <= -rate * 100 + 0.3:
                limit_down += 1
        streak = new_streak
        seal = (limit_up / (limit_up + broken)) if (limit_up + broken) > 0 else None
        rows.append({
            "date": d, "up": up, "down": down, "flat": flat,
            "limitUp": limit_up, "limitDown": limit_down, "broken": broken,
            "maxBoard": max_board,
            "sealRate": round(seal, 4) if seal is not None else None,
            "score": score_of(up, down, limit_up, broken, max_board),
        })
    OUT.write_text(json.dumps({"source": mkt_path.name, "generated_at": __import__("datetime").datetime.now().isoformat(timespec="seconds"), "rows": rows}, ensure_ascii=False), encoding="utf-8")
    print(f"[senti] {len(rows)} days -> {OUT.name}", flush=True)
    last = rows[-1]
    print("[senti] last:", json.dumps({k: last[k] for k in ("date", "up", "down", "limitUp", "broken", "maxBoard", "score")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
