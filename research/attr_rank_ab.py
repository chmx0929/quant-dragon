#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""排序键 A/B：把「突破幅度」提为第二键，与现行「板内当日涨幅最弱」对照。

为什么做
--------
2026-12-08 已验证两件事：
1. 加**第三键**无效——元组比较被前两键截断，156 个信号日里只有 2 天（都涨停）会走到第三键；
2. 现行第二键对贴线程度是**中性**的（组内贴线占比 21.0% vs 选中贴线率 21.2%）。

⇒ 剩下唯一值得试的，是把「突破幅度（收盘/MA7−1）」**提到第二键**，即
      V1 = (板块强度, 突破幅度, 自板块低点涨幅)   ← 取消「取最弱」
  以及一个对照
      V2 = (板块强度, -当日涨幅, 突破幅度)        ← 保留取最弱，仅把兜底键换掉（≈无效）

⚠ 本脚本用 monkey-patch 注入排序键，**不改任何源码**（`engine/v7_rank.py` 是唯一实现，
   正式采纳才需要改它 + `pick_v7` 两侧同步）。patch 会统计命中次数，
   **命中为 0 直接退非 0**——防止"改了但没生效"被误读成"无差异"。

口径
----
- 买点/卖点/风控全部沿用 P01 官方三件套，只动排序键；
- 绩效按**逐笔**复利（与基准同法），并给最大回撤；
- 这是**单账户回测**，不是笔级近似。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from config import v7 as V7                                    # noqa: E402
from research.rebuild import entry_factorial as entries        # noqa: E402
from research.rebuild import exit_factorial as exits           # noqa: E402
from research.rebuild import topdown_v9 as td                  # noqa: E402
from research.rebuild import v7_alignment_entry as alignment    # noqa: E402
from research.rebuild import v7_frontier as study              # noqa: E402
from research.rebuild import v7_ma_exit as frozen              # noqa: E402
from research.rebuild.exit_risk_factorial import CONFIGS, LEVELS, risk_flags  # noqa: E402

BASE_REPORT = ROOT / "reports/v7_base_latest.json"
OUT = ROOT / "artifacts"

_ORIG = td.rank_key
HITS = {"n": 0, "degraded": 0}
VARIANT = {"mode": "v1"}


def patched_rank_key(mode, *, sector_strength=None, in_sec_pct=None,
                     gain_since_low=None, bull_concepts=0):
    """V1 = (板块强度, 突破幅度)；V2 = (板块强度, -涨幅, 突破幅度)。"""
    if str(mode).strip().lower() != "insec":
        return _ORIG(mode, sector_strength=sector_strength, in_sec_pct=in_sec_pct,
                     gain_since_low=gain_since_low, bull_concepts=bull_concepts)
    f = sys._getframe(1)
    loc = f.f_locals
    try:
        C, ma_b, i, j = loc["C"], loc["ma_b"], loc["i"], loc["j"]
        dist = float(C[i, j] / ma_b[i, j] - 1.0)
        if not np.isfinite(dist):
            raise ValueError("dist 非有限")
    except Exception:
        HITS["degraded"] += 1
        return _ORIG(mode, sector_strength=sector_strength, in_sec_pct=in_sec_pct,
                     gain_since_low=gain_since_low, bull_concepts=bull_concepts)
    HITS["n"] += 1
    sv = -9.0 if sector_strength is None or not np.isfinite(float(sector_strength)) else float(sector_strength)
    g = -9.0 if gain_since_low is None or not np.isfinite(float(gain_since_low)) else float(gain_since_low)
    ip = -9.0 if in_sec_pct is None or not np.isfinite(float(in_sec_pct)) else float(in_sec_pct)
    if VARIANT["mode"] == "v1":
        return (sv, dist, g)
    return (sv, -ip, dist, g)


def perf(trades: list[dict]) -> dict:
    r = np.array([t["ret"] / 100.0 for t in trades], dtype=float)
    nav = np.cumprod(1.0 + r)
    peak = np.maximum.accumulate(nav)
    dd = float(np.max((peak - nav) / peak)) if len(nav) else 0.0
    return dict(n=len(r), win=round(100 * float((r > 0).mean()), 2),
                mean=round(100 * float(r.mean()), 2), median=round(100 * float(np.median(r)), 2),
                cum=round(100 * (float(nav[-1]) - 1.0), 2), dd=round(100 * dd, 2))


def run(variant: str) -> list[dict]:
    HITS["n"] = HITS["degraded"] = 0
    VARIANT["mode"] = variant
    td.rank_key = patched_rank_key
    try:
        buy, sell, risk_index = V7.FACTORIAL_BUY_PROFILE, V7.FACTORIAL_SELL_PROFILE, V7.FACTORIAL_RISK_INDEX
        profile = entries.decode_profile(buy)
        base = study.read(alignment.BASE)
        frozen.validate(base)
        entry_filter = alignment.EntryFilter("__".join(("base", profile["stock"], profile["industry"])))
        exit_filter = exits.OfficialExit(sell)
        overrides = profile["params"] | exit_filter.required_overrides
        risk_profile = dict(zip(LEVELS, CONFIGS[risk_index], strict=True))

        def holding_rules(closes, entry, hold):
            return [rule for (rule, threshold), flags in risk_flags(closes, entry, np.bool_(hold))
                    if risk_profile[rule] == threshold and flags[-1]]

        out = OUT / f"rank_ab_{variant}.json"
        args = frozen.frozen_args(base, overrides) + ["--out", str(out)]
        previous = sys.argv
        try:
            sys.argv = [str(study.KERNEL), *args]
            code = td.main(entry_filter=entry_filter, exit_study=exit_filter,
                           holding_rules=holding_rules)
        finally:
            sys.argv = previous
        if code:
            raise RuntimeError(f"内核退码 {code}")
    finally:
        td.rank_key = _ORIG
    hits, deg = HITS["n"], HITS["degraded"]
    print(f"[{variant}] 排序键命中 {hits} 次 / 退化 {deg} 次", flush=True)
    if hits == 0:
        raise RuntimeError(f"{variant}: 排序键一次都没命中 ⇒ patch 未生效，结果不可用")
    return json.loads(out.read_text(encoding="utf-8"))["trades"]


def main() -> int:
    official = json.loads(BASE_REPORT.read_text(encoding="utf-8"))["trades"]
    base_p = perf(official)
    print(f"\n===== 基准 P01（现行排序）=====", flush=True)
    print(f"  笔数 {base_p['n']} / 胜率 {base_p['win']}% / 均值 {base_p['mean']:+}% "
          f"/ 中位 {base_p['median']:+}% / 累计 {base_p['cum']:+.2f}% / 回撤 {base_p['dd']:.2f}%", flush=True)

    results = {"base": base_p}
    for v in ("v1", "v2"):
        trades = run(v)
        p = perf(trades)
        results[v] = p
        same = {(t["c"], t["d"], t["x"]) for t in trades} == {(t["c"], t["d"], t["x"]) for t in official}
        print(f"\n===== {v} =====", flush=True)
        print(f"  笔数 {p['n']} / 胜率 {p['win']}% / 均值 {p['mean']:+}% "
              f"/ 中位 {p['median']:+}% / 累计 {p['cum']:+.2f}% / 回撤 {p['dd']:.2f}%", flush=True)
        if same:
            print("  ⚠ 逐笔 (代码,买入日,卖出日) 与基准**完全相同** ⇒ 该变体对选股零影响", flush=True)
        else:
            common = {(t["c"], t["d"]) for t in trades} & {(t["c"], t["d"]) for t in official}
            print(f"  与基准不同：变体 {p['n']} 笔 vs 基准 {len(official)} 笔，"
                  f"共同买入对 {len(common)} 个", flush=True)
        print(f"  差额：累计 {p['cum'] - base_p['cum']:+.2f}pp / 回撤 {p['dd'] - base_p['dd']:+.2f}pp", flush=True)

    (OUT / "rank_ab_result.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    print("\n[产物] artifacts/rank_ab_result.json", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
