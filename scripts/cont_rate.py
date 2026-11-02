#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""次日续板率探针（**只读**）—— R9 全会唯一「有统计功效」的外生状态变量。

## 为什么需要它（2026-10-17 R9 复审）

收益型判据在 2026 年**测不出任何东西**：月度收益 t=0.51、净值斜率 t=1.19（R²=0.008）。
而次日续板率在 2025 vs 2026 上：差 5.23pp、SE 0.709、**t=7.38** —— 功效高约 14 倍。

原因：它**外生**（不由策略自己决定），且日频样本量足够。

## ★ 铁律：这是「状态标签」，**不是闸门**

只见过 **一个** 结构断点（2025→2026）。拿它进下单路径 = 用单个样本外事件改策略，
且违反「须先回测证明正增量」。

复审裁定：`stage=shadow` / `verifiable=false` / `advisory_only=true`。
**禁止**：写 levels、改买单、进 `engine/theme_pick.py` 的任何 gate。

## ★ 阈值口径不能混（本轮踩过的坑）

- **日度**序列的 20 分位 = **16.67%**
- **滚动 20 日均值**序列的 20 分位 = **20.40%**  ← 触发量是滚动均值，必须用这个

用 16.67% 去判滚动均值，2024–25 **一次都不会触发**（等于把闸门定在 0 分位）。
自检点：`--check` 断言 2024–25 触发率 ≈ 20%、2026 ≈ 82%；偏离 >5pp 即判口径不一致。

★ 2026 的两个读数：**连续滚动 = 81.9%**（本探针采用，与实盘逐日推进一致）；
  **分年各自滚动 = 91.4%**（每年开头 19 天被丢弃，边界效应抬高）。引用时必须注明是哪个。

用法：
    python scripts/cont_rate.py                     # 打印分年 + 最新值
    python scripts/cont_rate.py --date 20261016     # 指定基准日
    python scripts/cont_rate.py --check             # 口径自检（退 1 = 口径不符）
    python scripts/cont_rate.py --write             # 落盘 data/live/cont_rate_<date>.json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

LIMITS_GLOB = "data/backtest/cache/limits_*.pkl"
ROLL_WIN = 20
BASE_YEARS = ("2024", "2025")   # ★ 阈值只在前两年定，2026 只做检验（不许同段既选参又验证）
CHECK_YEAR = "2026"


def _quantile(vals: list[float], p: float) -> float:
    """线性插值分位数（与 numpy 默认一致，避免自己写错端点）。"""
    if not vals:
        raise ValueError("空序列无法取分位")
    s = sorted(vals)
    if len(s) == 1:
        return s[0]
    pos = p * (len(s) - 1)
    lo = int(pos)
    hi = min(lo + 1, len(s) - 1)
    frac = pos - lo
    return s[lo] * (1 - frac) + s[hi] * frac


def load_limits() -> dict[str, set]:
    """读涨停缓存（date → set(ts_code)）。**只读**，不触发任何抓取。"""
    import pickle
    cands = sorted(ROOT.glob(LIMITS_GLOB))
    if not cands:
        raise SystemExit(f"✗ 找不到 {LIMITS_GLOB}；本探针只读，不联网补数据")
    with open(cands[-1], "rb") as fh:
        return pickle.load(fh)


def daily_cont(limits: dict[str, set]) -> list[tuple[str, float]]:
    """日频次日续板率：`|L_t ∩ L_{t+1}| / |L_t|`（t 为有涨停的交易日）。"""
    days = sorted(limits)
    out: list[tuple[str, float]] = []
    for i in range(len(days) - 1):
        cur, nxt = limits[days[i]], limits[days[i + 1]]
        if not cur:
            continue
        out.append((days[i], len(cur & nxt) / len(cur)))
    return out


def rolling(seq: list[tuple[str, float]], win: int = ROLL_WIN) -> list[tuple[str, float]]:
    out = []
    for i in range(len(seq) - win + 1):
        out.append((seq[i + win - 1][0], sum(v for _, v in seq[i:i + win]) / win))
    return out


def summarize(seq: list[tuple[str, float]], thr: float) -> dict:
    """把一个序列压成「均值 / 分位 / 触发率」三元组。"""
    vals = [v for _, v in seq]
    below = sum(1 for v in vals if v < thr)
    return {"n": len(vals), "mean_pct": round(sum(vals) / len(vals) * 100, 2),
            "median_pct": round(_quantile(vals, 0.5) * 100, 2),
            "min_pct": round(min(vals) * 100, 2),
            "trigger_pct": round(below / len(vals) * 100, 1)}


def main() -> int:
    ap = argparse.ArgumentParser(description="次日续板率探针（只读 · 状态标签，不作闸门）")
    ap.add_argument("--date", help="基准日（8 位）；不传取缓存最后一天")
    ap.add_argument("--check", action="store_true", help="口径自检：触发率应 ≈20%% / ≈91.4%%")
    ap.add_argument("--write", action="store_true", help="落盘 data/live/cont_rate_<date>.json")
    args = ap.parse_args()

    limits = load_limits()
    daily = daily_cont(limits)
    if not daily:
        raise SystemExit("✗ 涨停缓存为空，无法计算续板率")

    roll_all = rolling(daily)
    base_roll = [v for d, v in roll_all if d[:4] in BASE_YEARS]
    base_daily = [v for d, v in daily if d[:4] in BASE_YEARS]
    if not base_roll:
        raise SystemExit(f"✗ {BASE_YEARS} 无滚动均值样本，无法定阈值")

    thr = _quantile(base_roll, 0.20)          # ★ 与触发量同口径
    thr_daily = _quantile(base_daily, 0.20)   # 仅用于说明「混口径」的后果

    print(f"阈值（滚动 {ROLL_WIN} 日均值的 20 分位，= 触发同口径）= {thr*100:.2f}%")
    print(f"对照：日度序列 20 分位 = {thr_daily*100:.2f}%（★ 不可用于判滚动均值）")
    print()
    print(f"{'年':<8}{'日频 n':>8}{'日频均值':>10}{'滚动 n':>8}{'滚动均值':>10}"
          f"{'滚动最低':>10}{'触发率':>9}{'用日阈值触发':>13}")
    per_year: dict[str, dict] = {}
    for y in ("2024", "2025", "2026"):
        ds = [(d, v) for d, v in daily if d.startswith(y)]
        rs = [(d, v) for d, v in roll_all if d.startswith(y)]
        if not ds or not rs:
            continue
        s_d, s_r = summarize(ds, thr), summarize(rs, thr)
        wrong = summarize(rs, thr_daily)["trigger_pct"]
        per_year[y] = {"daily": s_d, "rolling": s_r, "trigger_with_daily_thr_pct": wrong}
        print(f"{y:<8}{s_d['n']:>8}{s_d['mean_pct']:>9.2f}%{s_r['n']:>8}"
              f"{s_r['mean_pct']:>9.2f}%{s_r['min_pct']:>9.2f}%"
              f"{s_r['trigger_pct']:>8.1f}%{wrong:>12.1f}%")

    # ---- 基准日取值 ----
    as_of = args.date or roll_all[-1][0]
    hist = [(d, v) for d, v in roll_all if d <= as_of]
    if not hist:
        raise SystemExit(f"✗ {as_of} 之前无滚动均值样本")
    cur_d, cur_v = hist[-1]
    ok = cur_v >= thr
    print()
    print(f"基准日 {as_of} ⇒ 取用 {cur_d} 的滚动 {ROLL_WIN} 日均值 = {cur_v*100:.2f}%"
          f"（阈值 {thr*100:.2f}%）⇒ **{'可运作' if ok else '低于阈值'}**")
    if not ok:
        print("  ⚠ 若据此关闭「打板分支」，须先回测证明正增量 —— 本轮裁定：**只作展示标签**，"
              "不进下单路径。")

    # ---- 自检 ----
    if args.check:
        print()
        bad = []
        base_roll_seq = [(d, v) for d, v in roll_all if d[:4] in BASE_YEARS]
        b_trig = summarize(base_roll_seq, thr)["trigger_pct"]
        if abs(b_trig - 20.0) > 5.0:
            bad.append(f"{BASE_YEARS} 触发率 {b_trig}% 偏离 20% 超过 5pp（分位定义要求 ≈20%）")
        c = per_year.get(CHECK_YEAR, {}).get("rolling", {})
        if c and abs(c.get("trigger_pct", 0) - 81.9) > 5.0:
            bad.append(f"{CHECK_YEAR} 触发率 {c.get('trigger_pct')}% 偏离 81.9% 超过 5pp")
        w = summarize(base_roll_seq, thr_daily)["trigger_pct"]
        if w > 0.5:
            bad.append(f"用日度阈值判滚动均值出现 {w}% 触发 —— 应为 0（说明混了口径）")
        if bad:
            print("✗ 口径自检未通过：")
            for b in bad:
                print("   -", b)
            return 1
        print("✓ 口径自检通过（2024–25 触发率 ≈20%、2026 ≈82%、日度阈值对滚动均值零触发）")
        print("  ★ 2026 用「连续滚动」= 81.9%；若按「分年各自滚动」（每年开头 19 天被丢弃）"
              "会得 91.4%（边界效应抬高）。本探针取连续滚动，与实盘逐日推进一致。")

    if args.write:
        out = {
            "as_of": as_of, "used_date": cur_d,
            "roll_win": ROLL_WIN, "threshold_pct": round(thr * 100, 2),
            "threshold_basis": f"{'/'.join(BASE_YEARS)} 滚动均值 20 分位（与触发量同口径）",
            "value_pct": round(cur_v * 100, 2), "above_threshold": bool(ok),
            "daily_threshold_pct_for_reference": round(thr_daily * 100, 2),
            "by_year": per_year,
            "advisory_only": True, "verifiable": False, "stage": "shadow",
            "note": "状态标签，非闸门；只见过一个结构断点，禁止进入下单路径或任何 gate",
        }
        p = ROOT / "data" / "live" / f"cont_rate_{as_of}.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n✓ 已落盘 {p.relative_to(ROOT)}（含 advisory_only=true）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
