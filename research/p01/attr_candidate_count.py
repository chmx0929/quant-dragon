#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""P01 信号日候选数统计 —— 用来判断「排序第三键（突破幅度）」是否有生效空间。

为什么需要这个脚本
------------------
2026-12-08 的破 MA5 归因（`research/p01/attr_break_ma5.py`）给出一个候选改进：
在排序键「板块强度 → 板内当日涨幅最弱」之后加**第三键 = 突破幅度大者优先**。

但这条改动**只在同日存在多个候选时才有意义**。如果 156 笔里绝大多数信号日
只有 1 个候选，改了等于没改（纯增加复杂度），必须先量出分布再决定。

做法（不重写内核，避免口径漂移）
--------------------------------
直接复用 P01 的**官方组装链**（`verify_factorial_direct.run` 那套）：
  `alignment.EntryFilter` + `exits.OfficialExit` + `exit_risk_factorial.risk_flags`
再给内核加最小侵入的官方开关 `--dump-cands`——它只在候选点 `append`，
**不改变任何买卖决策**（记录点在 entry_filter 之后、best 选择之前）。

口径提醒
--------
· 候选扫描只在**空仓日**执行（`len(projected) >= max_pos` 直接 continue）
  ⇒ dump 里的 day 天然就是「可买日」，与「信号日」同义。
· `topdown_v9` 对 best 会**再 append 一次**（1802-1804 行），所以必须 `set()` 去重，
  否则每天固定虚高 1 个。
· 买入成交日 `d` ≠ 信号日；信号日 = `d` 的前一交易日（与 attr_break_ma5 同口径）。

自检（fail-closed，任一不过就退非 0）
-------------------------------------
1. 重跑的逐笔必须与 `reports/v7_base_latest.json` **笔数一致**（156 笔）；
2. 信号日集合必须全部能在 dump 的日期集合里找到；
3. dump 的交易日数必须 ≥ 平仓笔数（否则说明大量信号日没记录到候选）。
"""
from __future__ import annotations

import json
import os
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from config import v7 as V7                                    # noqa: E402
from research.rebuild import entry_factorial as entries        # noqa: E402
from research.rebuild import exit_factorial as exits           # noqa: E402
from research.rebuild import topdown_v9                        # noqa: E402
from research.rebuild import v7_alignment_entry as alignment    # noqa: E402
from research.rebuild import v7_frontier as study              # noqa: E402
from research.rebuild import v7_ma_exit as frozen              # noqa: E402
from research.rebuild.exit_risk_factorial import CONFIGS, LEVELS, risk_flags  # noqa: E402

BASE_REPORT = ROOT / "reports/v7_base_latest.json"
CACHE = ROOT / "data/backtest/cache/marketx_20220104_20261204.pkl"
OUT_DIR = ROOT / "artifacts"
DUMP = OUT_DIR / "cand_dump_p01.json"
RERUN = OUT_DIR / "cand_rerun_p01.json"


def replay_with_candidates() -> dict:
    """按官方组装链跑一次 P01，并记录全部候选。返回 dump/重跑产物路径。"""
    buy, sell, risk_index = V7.FACTORIAL_BUY_PROFILE, V7.FACTORIAL_SELL_PROFILE, V7.FACTORIAL_RISK_INDEX
    profile = entries.decode_profile(buy)
    base = study.read(alignment.BASE)
    frozen.validate(base)
    entry_filter = alignment.EntryFilter("__".join(("base", profile["stock"], profile["industry"])))
    exit_filter = exits.OfficialExit(sell)
    overrides = profile["params"] | exit_filter.required_overrides
    if not 0 <= risk_index < len(CONFIGS):
        raise ValueError(f"未知 risk_index={risk_index}")
    risk_profile = dict(zip(LEVELS, CONFIGS[risk_index], strict=True))

    def holding_rules(closes, entry, hold):
        return [rule for (rule, threshold), flags in risk_flags(closes, entry, np.bool_(hold))
                if risk_profile[rule] == threshold and flags[-1]]

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    args = frozen.frozen_args(base, overrides) + ["--dump-cands", str(DUMP), "--out", str(RERUN)]
    previous = sys.argv
    try:
        sys.argv = [str(study.KERNEL), *args]
        code = topdown_v9.main(entry_filter=entry_filter, exit_study=exit_filter,
                               holding_rules=holding_rules)
    finally:
        sys.argv = previous
    if code:
        raise RuntimeError(f"内核退码 {code}")
    return dict(dump=DUMP, rerun=RERUN, risk=risk_profile)


def trading_calendar() -> list[str]:
    import pickle
    keys = pickle.loads(CACHE.read_bytes()).keys()
    return sorted(str(k) for k in keys)


def main() -> int:
    info = replay_with_candidates()
    trades = json.loads(RERUN.read_text(encoding="utf-8"))["trades"]
    official = json.loads(BASE_REPORT.read_text(encoding="utf-8"))["trades"]

    # ---- 自检 1：笔数必须一致
    print(f"[自检1] 重跑 {len(trades)} 笔 / 官方基准 {len(official)} 笔", flush=True)
    if len(trades) != len(official):
        print("✗ 笔数不一致 ⇒ 参数或缓存已漂移，停止统计", flush=True)
        return 3
    # 逐笔 (c,d,x) 比对（顺序可能因遍历顺序一致，但仍按集合比更稳）
    sig = lambda t: (t["c"], t["d"], t["x"], round(float(t["ret"]), 3))  # noqa: E731
    if set(map(sig, trades)) != set(map(sig, official)):
        print("✗ 逐笔不一致 ⇒ 重跑不可作为候选统计依据", flush=True)
        return 4
    print("[自检1] 逐笔 (代码,买入日,卖出日,收益) 全等 ✓", flush=True)

    # ---- 候选清单（去重：内核会对 best 重复 append）
    raw = json.loads(DUMP.read_text(encoding="utf-8"))
    cands: dict[str, set[str]] = defaultdict(set)
    for day, code in raw:
        cands[str(day)].add(code)
    print(f"[dump] 原始 {len(raw)} 条 → 去重后 {sum(len(v) for v in cands.values())} 个"
          f"（{len(cands)} 个交易日）", flush=True)

    cal = trading_calendar()
    idx = {d: i for i, d in enumerate(cal)}

    # ---- 映射到每笔交易的信号日
    rows = []
    missing = 0
    for t in trades:
        d = str(t["d"])
        if d not in idx or idx[d] == 0:
            missing += 1
            continue
        sig_day = cal[idx[d] - 1]
        rows.append(dict(code=t["c"], buy_day=d, sig_day=sig_day,
                         n=len(cands.get(sig_day, ())), ret=float(t["ret"]),
                         rules=t.get("exit_rules") or []))
    if missing:
        print(f"✗ {missing} 笔找不到信号日 ⇒ 日历不匹配", flush=True)
        return 5
    print(f"[自检2] {len(rows)} 笔全部映射到信号日 ✓", flush=True)

    # ---- 自检 3：每个信号日都必须真的出现在 dump 里（否则口径不是"当日候选"）
    absent = [r for r in rows if r["n"] == 0]
    print(f"[自检3] 信号日无候选记录的笔数：{len(absent)}"
          f"（应为 0；非 0 说明 dump 没覆盖该日）", flush=True)
    if absent:
        for r in absent[:5]:
            print("   ", r, flush=True)
        return 6

    # ---- 分布
    cnt = Counter(r["n"] for r in rows)
    print("\n===== 每笔交易的信号日候选数分布 =====", flush=True)
    tot = len(rows)
    for k in sorted(cnt):
        lab = "1（唯一，第三键不生效）" if k == 1 else f"{k}"
        print(f"  {lab:>22s} : {cnt[k]:3d} 笔  {100*cnt[k]/tot:5.1f}%", flush=True)
    multi = [r for r in rows if r["n"] >= 2]
    print(f"\n  多候选（第三键可能改写选择）: {len(multi)} 笔 / {100*len(multi)/tot:.1f}%", flush=True)
    print(f"  单候选（第三键完全无效）    : {tot-len(multi)} 笔 / {100*(tot-len(multi))/tot:.1f}%", flush=True)

    # ---- 多候选里，第三键真正会改写的比例：第二键（涨幅）是否已唯一决定
    #      只有「同板块 + 同涨幅」并列时第三键才起作用；否则第二键已定。
    #      更实用的口径：多候选里，被选中者是否本来就是「突破幅度最大」的那只。
    print("\n===== 多候选日的实际选择情况 =====", flush=True)
    # 需要突破幅度：从内核 dump 拿不到，改从官方逐笔的 brk 字段取（若有）
    has_brk = sum(1 for t in trades if t.get("brk") is not None)
    print(f"  逐笔含 brk（突破幅度）字段：{has_brk}/{len(trades)}", flush=True)

    result = dict(
        trades=len(rows), n_dist={str(k): v for k, v in sorted(cnt.items())},
        single=sum(1 for r in rows if r["n"] == 1), multi=len(multi),
        multi_pct=round(100 * len(multi) / tot, 2),
        mean_n=round(float(np.mean([r["n"] for r in rows])), 2),
        rows=rows, risk=info["risk"],
    )
    (OUT_DIR / "cand_count_summary.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n[产物] artifacts/cand_count_summary.json", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
