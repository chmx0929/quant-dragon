#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""★ 鹊桥相会 · **分钟级**检验（2026-10-12）—— 只测日线测不到的三件事。

为什么还要单独做一遍分钟级
--------------------------
日线研究（scripts/backtest_queqiao.py）已给出结论：形态整体无 alpha、
「买点」这一层没有增加价值。但它的成交价口径是 `close[sig_day]`，而**教材的
买点本质上是日内事件**（"缺口附近企稳 / 微补后立刻收回 / 二次起爆"）。
所以有三件事日线**结构上测不了**，必须用分钟线：

  Q1 **可成交性**：信号日尾盘若**封死涨停**，则「以收盘价成交」是假的 ——
     该样本不可交易。不先查这条，讨论"有没有价值"就没有前提。
  Q2 **「企稳」的日内质量**：教材说"微补后立刻收回"。日线只能看到
     `low < 缺口下沿 ∧ close > 缺口下沿`，看不到**破了多久才收回**。
     用分钟线量化「破位深度 / 收回耗时」，看它是否区分后续收益。
  Q3 **日内更早的确认点**：若"企稳"能在日内提前确认，就能比收盘价买得更便宜。
     这是纪律 43 的方法（信号价 ≠ 可执行价），对象换成鹊桥形态。

★ **不改变任何策略参数**（纪律 31 策略冻结期）；本脚本只产出研究结论，不接线上。

★ 先声明两条**已有结论**，避免重复劳动、也避免夸大本脚本的价值：
  · 纪律 42：日内路径对**离场判定**零收益（日线 OHLC 已足够精确，7242 条 plan 0 例歧义）。
  · 纪律 43：`intraday.py` 的日内择时在可执行口径下**买贵约 0.3%**，无证据改善成本。
  本脚本测的是**入场端 + 形态本身**，与前两者对象不同，故仍需单独测；
  但预期也必须说在前面 —— **分钟线不会改变"选股 alpha"的符号**，
  它只能改「这单到底能不能成交、成交在哪」。

口径同源（纪律 10 / 11）
------------------------
  · 信号清单取 `data/backtest/queqiao_signals.json`（由日线脚本产出），
    命中时**比对 `params_sha1`**，不只看文件在不在。
  · 缺口上下沿、前瞻收益、基准超额**全部沿用日线脚本的字段**，不在本脚本重算。

输出
----
  data/backtest/queqiao_intraday.json
  分钟线缓存 data/backtest/cache/qq_mins_1min.pkl（可重建，失败不静默）

用法
----
    E:/anaconda3/python.exe scripts/backtest_queqiao_intraday.py
    E:/anaconda3/python.exe scripts/backtest_queqiao_intraday.py --limit 30
"""
from __future__ import annotations

import argparse
import json
import pickle
import statistics
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from quant.screen.intraday import _pro, fetch_mins  # noqa: E402
from scripts.backtest_queqiao import (  # noqa: E402
    DATA_DIR, OUT_SIGNALS, PARAMS, params_fingerprint,
)

OUT = DATA_DIR / "backtest" / "queqiao_intraday.json"
CACHE = DATA_DIR / "backtest" / "cache" / "qq_mins_1min.pkl"

FREQ = "1min"
MIN_BARS = 200          # 一个完整交易日的 1min 应 ~241 根；明显不足视为取数不完整
SEAL_TAIL = 10          # 尾盘 10 分钟「一字不动且位于当日最高」= 封死涨停
FAST_RECLAIM_MIN = 60   # 「立刻收回」的数值化：破位后 60 分钟内收回
H = "20"                # 主口径前瞻期（与日线报告主表一致）


# ─────────────────────────── 缓存 ───────────────────────────

def load_cache() -> dict:
    if CACHE.exists():
        try:
            with CACHE.open("rb") as f:
                return pickle.load(f)
        except Exception as e:  # noqa: BLE001
            print(f"[qq-intra] 缓存损坏，将重建：{type(e).__name__}: {e}", file=sys.stderr)
    return {}


def save_cache(c: dict) -> None:
    """★ 纪律：缓存写盘失败**不得静默**（P0-2）。"""
    try:
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        tmp = CACHE.with_name(CACHE.name + ".tmp")
        with tmp.open("wb") as f:
            pickle.dump(c, f, protocol=4)
        tmp.replace(CACHE)
    except Exception as e:  # noqa: BLE001
        print(f"[qq-intra] ★分钟线缓存写盘失败（不静默）：{type(e).__name__}: {e}",
              file=sys.stderr)


# ─────────────────────────── 单例特征 ───────────────────────────

def analyze(sig: dict, bars: list[dict]) -> dict:
    """从一天的分钟线里取三个问题的特征。bars 为**时间升序**。"""
    gap_low = sig["gap_low"]
    lows = [b["low"] for b in bars]
    closes = [b["close"] for b in bars]
    day_high = max(b["high"] for b in bars)
    close_d = bars[-1]["close"]                      # 收盘 = 最后一根分钟收盘

    # ── Q1：尾盘是否封死涨停 ──
    tail = bars[-SEAL_TAIL:]
    flat = all(abs(b["high"] - b["low"]) < 1e-9 for b in tail)
    at_high = abs(tail[-1]["close"] - day_high) < 1e-9
    sealed = bool(flat and at_high)

    # ── Q2：破位与收回 ──
    i_min = min(range(len(lows)), key=lambda i: lows[i])
    intraday_low = lows[i_min]
    breached = intraday_low < gap_low
    breach_depth_pct = round((gap_low - intraday_low) / gap_low * 100, 2) if breached else 0.0
    breach_hm = bars[i_min]["hm"] if breached else None
    reclaim_min = None
    if breached:
        for j in range(i_min, len(bars)):
            if closes[j] >= gap_low:
                reclaim_min = j - i_min                 # 1min ⇒ 差值即分钟
                break
    if not breached:
        bucket = "未破缺口"
    elif reclaim_min is not None and reclaim_min <= FAST_RECLAIM_MIN:
        bucket = "破位≤60分钟收回"
    else:
        bucket = "破位>60分钟或未收回"

    # ── Q3：日内「企稳」确认点（最后一次 close < 缺口下沿 的下一根） ──
    below = [i for i, v in enumerate(closes) if v < gap_low]
    stab_i = min((below[-1] + 1) if below else 0, len(bars) - 1)
    stab_hm = bars[stab_i]["hm"]
    stab_px = closes[stab_i]

    return {
        "code": sig["code"], "date": sig["date"], "label": sig["label"],
        "year": sig["year"], "gap_low": gap_low, "close_d": round(close_d, 4),
        "sealed": sealed,
        "breached": breached, "breach_depth_pct": breach_depth_pct,
        "breach_hm": breach_hm, "reclaim_min": reclaim_min, "bucket": bucket,
        "stab_hm": stab_hm, "stab_px": round(stab_px, 4),
        "stab_vs_close_pct": round((stab_px / close_d - 1) * 100, 3),
    }


# ─────────────────────────── 聚合 ───────────────────────────

def _fwd(sig: dict, h: str) -> dict | None:
    f = sig.get("fwd") or {}
    return f.get(h) or f.get(int(h))


def _agg(items: list[dict], h: str = H) -> dict:
    """按组聚合前瞻收益与**超额**的中位数（超额才是形态自己的贡献）。"""
    rets, exc = [], []
    for s in items:
        f = _fwd(s, h)
        if not f:
            continue
        rets.append(f["ret"])
        if f.get("excess") is not None:
            exc.append(f["excess"])
    return {
        "n": len(rets),
        "ret_median_pct": round(statistics.median(rets) * 100, 2) if rets else None,
        "excess_median_pct": round(statistics.median(exc) * 100, 2) if exc else None,
    }


def _by_year(items: list[dict], h: str = H) -> dict:
    out = {}
    for y in sorted({s["year"] for s in items}):
        out[y] = _agg([s for s in items if s["year"] == y], h)
    return out


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="鹊桥相会 · 分钟级检验")
    ap.add_argument("--limit", type=int, default=0, help="只跑前 N 例（冒烟用）")
    ap.add_argument("--refresh", action="store_true", help="忽略分钟线缓存，全部重取")
    ap.add_argument("--out", default=str(OUT))
    args = ap.parse_args()

    if not OUT_SIGNALS.exists():
        raise SystemExit(f"缺少 {OUT_SIGNALS}，请先跑 scripts/backtest_queqiao.py")
    doc = json.loads(OUT_SIGNALS.read_text(encoding="utf-8"))

    # ★ 纪律 10：命中派生件必须**比对指纹**，不能只看"文件存在 + 条数相等"。
    fp_now = params_fingerprint(PARAMS)
    if doc.get("params_sha1") != fp_now:
        raise SystemExit(f"信号清单口径指纹不一致：文件 {doc.get('params_sha1')} "
                         f"vs 当前 PARAMS {fp_now} —— 请重跑 scripts/backtest_queqiao.py")

    sigs = doc["signals"]
    if args.limit:
        sigs = sigs[: args.limit]
    print(f"[qq-intra] 信号 {len(sigs)} 例 · 口径指纹 {fp_now[:12]} · "
          f"窗口 {doc['window']['start']}~{doc['window']['end']}")

    cache = {} if args.refresh else load_cache()
    pro = None
    n_fetch, n_no_mins, n_short = 0, 0, 0
    rows: list[dict] = []
    for k, sig in enumerate(sigs, 1):
        key = f"{sig['code']}|{sig['date']}"
        bars = cache.get(key)
        if bars is None:
            if pro is None:
                pro = _pro()
            bars = fetch_mins(pro, sig["code"], sig["date"], freq=FREQ)
            cache[key] = bars
            n_fetch += 1
            if n_fetch % 50 == 0:
                save_cache(cache)
                print(f"[qq-intra] 已取 {n_fetch} 例（{k}/{len(sigs)}）", file=sys.stderr)
        if not bars:
            n_no_mins += 1
            continue
        if len(bars) < MIN_BARS:
            n_short += 1
            continue
        rows.append({**analyze(sig, bars), "fwd": sig.get("fwd")})
    save_cache(cache)

    base = _agg(rows)
    print(f"[qq-intra] 有效 {len(rows)} 例 / 无分钟线 {n_no_mins} 例 / 不足 {MIN_BARS} 根 {n_short} 例")
    print(f"[qq-intra] 全样本 20 日：中位 {base['ret_median_pct']}% "
          f"（超额 {base['excess_median_pct']}%）")

    # ── Q1 可成交性 ──
    sealed = [r for r in rows if r["sealed"]]
    tradable = [r for r in rows if not r["sealed"]]
    q1 = {
        "n_sealed_tail": len(sealed),
        "pct_sealed_tail": round(100 * len(sealed) / len(rows), 2) if rows else None,
        "note": f"尾盘 {SEAL_TAIL} 分钟一字不动且位于当日最高 ⇒ 判「封死涨停」，"
                f"以收盘价成交不可信",
        "sealed_agg": _agg(sealed),
        "tradable_agg": _agg(tradable),
    }
    print(f"[qq-intra] Q1 尾盘封死 {len(sealed)} 例（{q1['pct_sealed_tail']}%）"
          f" ⇒ 可成交样本 {len(tradable)} 例")

    # ── Q2 日内「企稳」质量 ──
    buckets = defaultdict(list)
    for r in rows:
        buckets[r["bucket"]].append(r)
    q2 = {b: _agg(v) for b, v in sorted(buckets.items())}
    q2_year = {b: _by_year(v) for b, v in sorted(buckets.items())}
    print("[qq-intra] Q2 日内企稳质量（20 日：中位收益 / 超额中位）")
    for b, v in sorted(buckets.items()):
        a = q2[b]
        print(f"   {b:<18} n={a['n']:<4} {a['ret_median_pct']:+.2f}%"
              f"(超额 {a['excess_median_pct']:+.2f}%)")

    # ── Q3 日内提前确认的建仓成本 ──
    deltas, improve = [], 0
    q3_rows = []
    for r in rows:
        f = _fwd(r, H)
        if not f:
            continue
        close_d = r["close_d"]
        if r["stab_px"] <= 0:
            continue
        # 收盘价买 → 日内企稳点买：收益差 = (close_d / stab_px - 1) × (1 + 20日收益)
        d_pp = (close_d / r["stab_px"] - 1.0) * (1.0 + f["ret"]) * 100
        deltas.append(d_pp)
        if d_pp > 0:
            improve += 1
        q3_rows.append({**r, "delta_pp": round(d_pp, 3)})

    def _dstat(items):
        ds = [x["delta_pp"] for x in items]
        if not ds:
            return {"n": 0}
        return {"n": len(ds),
                "delta_median_pp": round(statistics.median(ds), 2),
                "delta_mean_pp": round(statistics.fmean(ds), 2),
                "improve_pct": round(100 * sum(1 for d in ds if d > 0) / len(ds), 1)}

    q3 = {
        "n": len(deltas),
        "delta_median_pp": round(statistics.median(deltas), 2) if deltas else None,
        "delta_mean_pp": round(statistics.fmean(deltas), 2) if deltas else None,
        "improve_pct": round(100 * improve / len(deltas), 1) if deltas else None,
        "note": "正数 = 在日内企稳点买入比「信号日收盘买入」更便宜（更划算）",
        "by_bucket": {b: _dstat([x for x in q3_rows if x["bucket"] == b])
                      for b in sorted({x["bucket"] for x in q3_rows})},
        # ★ 分年是必读项：Q2 的主结果就是被单一年份驱动的（见报告「已知局限」）
        "by_year": {y: _dstat([x for x in q3_rows if x["year"] == y])
                    for y in sorted({x["year"] for x in q3_rows})},
    }
    print(f"[qq-intra] Q3 日内企稳点 vs 收盘价：中位 {q3['delta_median_pp']}pp "
          f"（改善占 {q3['improve_pct']}%）")

    out = {
        "schema": 1,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "freq": FREQ,
        "window": doc["window"],
        "params_sha1": fp_now,
        "inputs": {"signals": str(OUT_SIGNALS), "n_signals": doc["n"]},
        "coverage": {
            "n_total": len(rows), "n_no_mins": n_no_mins, "n_short": n_short,
            "n_fetched": n_fetch, "min_bars": MIN_BARS,
            "bucket_counts": {b: len(v) for b, v in sorted(buckets.items())},
        },
        "baseline": base,
        "q1_tradability": q1,
        "q2_stabilize": q2,
        "q2_stabilize_by_year": q2_year,
        "q3_entry_timing": q3,
        "constants": {"seal_tail": SEAL_TAIL, "fast_reclaim_min": FAST_RECLAIM_MIN,
                      "horizon": H},
    }
    p = Path(args.out)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[qq-intra] → {p}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
