#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""容量-成本曲线：这套策略在多大资金下还能成立？

为什么需要
----------
既有口径对成本有两个极端：小账户（10 万）按固定 0.15%/边被**高估**，
大账户（1 亿）同样按 0.15%/边被**严重低估**。旧版 README §8 把它列为已知局限：
「滑点按固定值估计，未按个股流动性分档」。

做法
----
用**平方根冲击定律**（config/fees.py::impact_bps）把成本变成规模与流动性的函数：

    单边冲击(bp) = 半价差(bp) + k × 日波动(bp) × sqrt(参与率)

流动性与波动取自**真实市场数据**（data/backtest/cache/marketx_*.pkl，40 题材成分股），
毛期望取自回测（净期望 + 回测里扣掉的固定往返成本）。据此画出：
账户规模 → 参与率 → 单笔往返成本 → 单笔净期望 → 年度净期望。

从图上读出的**盈亏平衡规模**就是这套策略的容量上界。

用法
----
    E:/anaconda3/python.exe scripts/analyze_capacity.py
"""
from __future__ import annotations

import json
import statistics
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import config.fees as F  # noqa: E402

CACHE_DIR = ROOT / "data" / "backtest" / "cache"
RESULT_DIR = ROOT / "data" / "backtest"

# 既有回测里扣掉的固定往返成本（BUY_FEE 0.175% + SELL_FEE 0.225%）
BACKTEST_ROUND_TRIP_PCT = 0.40
N_POS = 20          # 线上默认并发仓位数（每题材 1 只）
HOLD_DAYS = 42.7    # 实测平均持仓（orderflow「A 线上当前」，max_hold=120）


def _load_pickle(pattern: str):
    fs = sorted(CACHE_DIR.glob(pattern))
    if not fs:
        return None
    import pickle
    with fs[0].open("rb") as fh:
        return pickle.load(fh)


def market_stats(mkt: dict, codes: set[str]) -> dict:
    """成分股的日中位成交额（元）与日中位绝对涨跌幅（%）。"""
    adv: list[float] = []
    sig: list[float] = []
    px: list[float] = []
    for d, rows in mkt.items():
        for c in codes:
            r = rows.get(c)
            if not r:
                continue
            a = float(r.get("amount") or 0) * 1000.0    # 千元 -> 元
            if a > 0:
                adv.append(a)
            p = float(r.get("close") or 0)
            if p > 0:
                px.append(p)
            sig.append(abs(float(r.get("pct_chg") or 0)))
    return {"adv_yuan": statistics.median(adv) if adv else 0.0,
            "sigma_pct": statistics.median(sig) if sig else 0.0,
            "price": statistics.median(px) if px else 10.0,
            "n_obs": len(adv)}


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    mkt = _load_pickle("marketx_*.pkl")
    themes = _load_pickle("portfolio_themes_*.pkl")
    if not mkt:
        print("[cap] 缺 marketx 缓存，先跑一次 scripts/backtest_ab_tx.py", file=sys.stderr)
        return 1
    codes = set().union(*themes.values()) if themes else set()
    st = market_stats(mkt, codes)
    if st["adv_yuan"] <= 0:
        print("[cap] 取不到成交额", file=sys.stderr)
        return 1

    # 毛期望：从已发布回测的净期望反推（净 + 回测扣掉的固定成本）
    gross = None
    for p in (RESULT_DIR.glob("orderflow_*.json"),):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except Exception:      # noqa: BLE001
            continue
        for r in d.get("results", []):
            if str(r.get("label", "")).startswith("A"):
                gross = float(r["mean"]) + BACKTEST_ROUND_TRIP_PCT
                break
        if gross is not None:
            break
    if gross is None:
        gross = 0.33 + BACKTEST_ROUND_TRIP_PCT      # 兜底：实测净 +0.33%

    turns = 244.0 / HOLD_DAYS
    sizes = [1e5, 3e5, 1e6, 3e6, 1e7, 3e7, 5e7, 1e8]
    rows = F.capacity_curve(sizes, st["price"], st["adv_yuan"], st["sigma_pct"],
                            N_POS, gross, turns)

    print(f"样本：{st['n_obs']:,} 个(股票×交易日)观测")
    print(f"日中位成交额 ADV = {st['adv_yuan']/1e8:.2f} 亿元  |  "
          f"日中位|涨跌幅| = {st['sigma_pct']:.2f}%  |  中位股价 {st['price']:.2f} 元")
    print(f"毛期望 {gross:.3f}%/笔（= 实测净 + 回测扣掉的 {BACKTEST_ROUND_TRIP_PCT:.2f}%）  |  "
          f"年换手 {turns:.1f} 次（均持 {HOLD_DAYS} 日）  |  {N_POS} 仓")
    print()
    print("%-10s %-12s %-12s %-12s %-12s %-12s %-10s" % (
        "账户(万)", "单笔(元)", "参与率%", "冲击bp/边", "往返成本%", "净期望%/笔", "年净%"))
    for r in rows:
        flag = "  ← 亏损" if r["net_edge_pct"] <= 0 else ""
        print("%-10.0f %-12.0f %-12.4f %-12.2f %-12.3f %-12.3f %-10.1f%s" % (
            r["account"], r["notional"], r["participation_pct"], r["impact_bps_side"],
            r["round_trip_pct"], r["net_edge_pct"], r["net_annual_pct"], flag))

    # 盈亏平衡规模（净期望跌破 0 的账户规模）
    be = None
    lo, hi = 1e5, 1e9
    for _ in range(60):
        mid = (lo + hi) / 2
        rt = F.round_trip_pct_impact(st["price"], mid / N_POS, st["adv_yuan"], st["sigma_pct"])
        if gross - rt > 0:
            lo = mid
        else:
            hi = mid
    be = lo
    print()
    print(f"★ 盈亏平衡规模 ≈ {be/1e4:,.0f} 万元"
          f"（参与率 {be/N_POS/st['adv_yuan']*100:.2f}%）；"
          f"超过它，冲击成本吃掉全部毛期望。")
    print(f"  对照：既有口径（固定 0.15%/边）在 100 万规模下往返 "
          f"{BACKTEST_ROUND_TRIP_PCT:.2f}%，本模型 "
          f"{F.round_trip_pct_impact(st['price'], 1e6/N_POS, st['adv_yuan'], st['sigma_pct']):.2f}%"
          f" ⇒ 小账户被高估、大账户被低估。")

    out = {"generated_at": datetime.now().isoformat(timespec="seconds"),
           "stats": st, "gross_edge_pct": round(gross, 3),
           "turns_per_year": round(turns, 2), "n_pos": N_POS,
           "hold_days": HOLD_DAYS,
           "break_even_account_wan": round(be / 1e4, 0),
           "curve": rows}
    p = RESULT_DIR / "capacity_curve.json"
    p.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n[cap] → {p}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
