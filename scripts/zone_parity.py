#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""★ 买区参数化**等价性**校验（2026-10-01）。

回答一个二值问题：**把买区几何参数化之后，默认口径有没有被动过？**

判据（必须全部满足，否则说明重构改坏了默认口径）：
  1. `compute_levels(rows)`（不传 zone）
     == `compute_levels(rows, zone=<六常量显式值>)`
     == `compute_levels(rows, zone={})`
     == `compute_levels(rows, zone={"zone_ref": 0.5})`     —— 逐位一致
  2. 默认 `entry_ref == entry_mid`（基准价口径不得漂移）
  3. `zone_ref="high"` ⇒ `entry_ref == buy_high`；
     `zone_ref=1.0`（数值）与 `"high"`（字符串）逐位一致
  4. 顺带量化「半个买区宽度」的**普遍性**：`zone_ref="high"` 相对默认**抬高止盈**的窗口占比
     （若接近 100% ⇒ 该偏差是系统性的，不是个别样本）

为什么值得单列一个脚本
--------------------
主路径定稿 +146.74% 是**全部结论的验收基准**。参数化一旦悄悄改动默认口径，
后续所有「买区优化」的比较都会失去参照 —— 这类错误不会报错，只会静默改数。

用法
----
    E:/anaconda3/python.exe scripts/zone_parity.py
    E:/anaconda3/python.exe scripts/zone_parity.py --step 8 --max-themes 40
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import scripts.backtest_ab_tx as TX  # noqa: E402
import scripts.backtest_orderflow as OF  # noqa: E402
import scripts.backtest_portfolio as PF  # noqa: E402
from quant.screen.levels import (  # noqa: E402
    ANCHOR_FALLBACK_ATR, ANCHOR_NEAR_ATR, ZONE_CAP_PCT, ZONE_FLOOR_PCT,
    ZONE_HIGH_ATR, ZONE_LOW_ATR, ZONE_REF, compute_levels,
)

# 参与逐位比较的字段（**含 entry_ref** —— 它是新增的基准价，最容易悄悄漂移）
KEYS = ("buy_low", "buy_high", "entry_mid", "entry_ref", "stop_loss",
        "take_profit_1", "take_profit_2", "anchor_kind", "anchor", "rr_ratio")

DEFAULT_ZONE = {
    "zone_low_atr": ZONE_LOW_ATR, "zone_high_atr": ZONE_HIGH_ATR,
    "zone_floor_pct": ZONE_FLOOR_PCT, "zone_cap_pct": ZONE_CAP_PCT,
    "anchor_fallback_atr": ANCHOR_FALLBACK_ATR, "anchor_near_atr": ANCHOR_NEAR_ATR,
}


def run(start: str, end: str, step: int, max_themes: int, use_themes: bool,
        max_codes: int = 500, inner: int = 7) -> dict:
    pro = TX._pro()
    cal = pro.trade_cal(exchange="SSE", start_date=start, end_date=end)
    all_days = sorted(str(d) for d in cal[cal["is_open"] == 1]["cal_date"])
    days = all_days[::step]
    mkt = TX.load_market(pro, days)
    codes = None
    th = {}
    if use_themes:
        th = PF.load_themes_cached(pro, max_themes)
        codes = set().union(*th.values())
        print(f"[parity] 题材 {len(th)} 个 / 成员 {len(codes)} 只", file=sys.stderr)
    hist = OF.build_hist_ohlc(mkt, days, codes)

    # ★ 确定性抽样：`hist` 是**并集**（顺序每进程随机）⇒ 必须先排序，
    #   再按等距取子集。直接按字典序取前 N 个会把抽样集中到代码小的股票上。
    items = sorted(hist.items())
    if max_codes and len(items) > max_codes:
        stride = len(items) / max_codes
        items = [items[int(i * stride)] for i in range(max_codes)]
    print(f"[parity] 抽样个股 {len(items)} 只 / 每只取 ~{len(days) // inner} 个窗口",
          file=sys.stderr)

    n_win = 0
    n_diff_def = n_diff_empty = n_diff_half = 0
    n_tp_raised = n_tp_same = 0
    bad_ref: list[str] = []
    bad_high: list[str] = []
    for c, h in items:
        for p in range(30, len(h["idx"]), inner):
            rows = OF._rows_window(h, p)
            base = compute_levels(rows)
            if base is None:
                continue
            n_win += 1
            a = tuple(getattr(base, k) for k in KEYS)
            if a != tuple(getattr(compute_levels(rows, zone=DEFAULT_ZONE), k) for k in KEYS):
                n_diff_def += 1
            if a != tuple(getattr(compute_levels(rows, zone={}), k) for k in KEYS):
                n_diff_empty += 1
            if a != tuple(getattr(compute_levels(rows, zone={"zone_ref": 0.5}), k) for k in KEYS):
                n_diff_half += 1
            if abs(base.entry_ref - base.entry_mid) > 1e-9:
                bad_ref.append(f"{c}@{p}")
            gh = compute_levels(rows, zone={"zone_ref": "high"})
            g1 = compute_levels(rows, zone={"zone_ref": 1.0})
            if abs(gh.entry_ref - gh.buy_high) > 1e-9:
                bad_high.append(f"{c}@{p}")
            if tuple(getattr(gh, k) for k in KEYS) != tuple(getattr(g1, k) for k in KEYS):
                bad_high.append(f"{c}@{p}(num)")
            if gh.take_profit_1 > base.take_profit_1:
                n_tp_raised += 1
            else:
                n_tp_same += 1

    res = {
        "window": {"start": start, "end": end, "step": step, "inner": inner,
                   "days_sampled": len(days), "windows": n_win,
                   "codes_sampled": len(items),
                   "themes": (len(th) if use_themes else 0)},
        "checks": {
            "no_zone_vs_explicit_defaults": n_diff_def,
            "no_zone_vs_empty_dict": n_diff_empty,
            "no_zone_vs_ref_0.5": n_diff_half,
            "entry_ref_ne_mid": len(bad_ref),
            "zone_ref_high_ne_buy_high": len(bad_high),
        },
        "tax_prevalence": {
            "windows": n_win,
            "tp_raised_by_ref_high": n_tp_raised,
            "tp_unchanged": n_tp_same,
            "pct_tp_raised": round(100.0 * n_tp_raised / n_win, 2) if n_win else 0.0,
            "note": ("zone_ref=high（= 挂单价）相对默认（买区中点）抬高止盈的窗口占比。"
                     "接近 100% ⇒ 「半个买区宽度的止盈税」是系统性的，不是个别样本。"),
        },
        "defaults": dict(DEFAULT_ZONE, zone_ref=ZONE_REF),
    }
    res["ok"] = all(v == 0 for v in res["checks"].values())
    return res


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="买区参数化等价性校验")
    ap.add_argument("--start", default="20240101")
    ap.add_argument("--end", default=None)
    ap.add_argument("--step", type=int, default=8, help="每 N 个交易日取 1 个（默认 8）")
    ap.add_argument("--max-themes", type=int, default=40)
    ap.add_argument("--max-codes", type=int, default=500,
                    help="确定性抽样个股上限（按代码排序后等距取）")
    ap.add_argument("--inner", type=int, default=7, help="每只股票每 N 个 K 线位置取 1 个")
    ap.add_argument("--codes", default=None, help="逗号分隔，指定则不用题材成分")
    ap.add_argument("--out", default=None, help="结果 JSON 路径（默认 data/backtest/zone_parity.json）")
    args = ap.parse_args()
    if args.end is None:
        from config.settings import latest_trade_date
        args.end = latest_trade_date() or ""
        if not args.end:
            print("[parity] 交易日历不可用", file=sys.stderr)
            return 2

    use_themes = not args.codes
    res = run(args.start, args.end, args.step, args.max_themes, use_themes,
              args.max_codes, args.inner)
    ck, tx_ = res["checks"], res["tax_prevalence"]
    print(f"[parity] 对比窗口 {res['window']['windows']} 个"
          f"（{res['window']['days_sampled']} 个采样日）")
    for k, v in ck.items():
        print(f"[parity]   {k:<32s} 差异 {v} 处")
    print(f"[parity] zone_ref=high 抬高止盈的窗口 {tx_['tp_raised_by_ref_high']}"
          f"/{tx_['windows']}（{tx_['pct_tp_raised']}%）"
          f"　未变化 {tx_['tp_unchanged']}")
    import json
    from config.settings import DATA_DIR
    _p = Path(args.out) if args.out else (DATA_DIR / "backtest" / "zone_parity.json")
    _p.parent.mkdir(parents=True, exist_ok=True)
    res["generated_at"] = __import__("datetime").datetime.now().isoformat(timespec="seconds")
    _p.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[parity] → {_p}")
    if res["ok"]:
        print("[parity] ✓ 默认口径未被参数化改动（逐位一致）")
        return 0
    print("[parity] ✗ 默认口径被动过了 —— 主路径定稿 +146.74% 的验收基准已失真，必须停下",
          file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
