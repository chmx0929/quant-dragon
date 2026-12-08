#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""排序第三键是否真的能生效 —— 量「前两键并列」的比例。

为什么必须先量这个
------------------
2026-12-08 的建议是「在 `板块强度 → 板内当日涨幅最弱` 之后加**第三键 = 突破幅度**」。
但 `rank_key("insec")` 返回的是元组 `(板块强度, -当日涨幅, 自板块低点涨幅)`，
**元组比较是字典序**：只有前两键**完全相等**时第三键才会被比较。

第二键是当日涨幅的浮点数（保留到 0.01%），两只不同股票精确相等的概率很低
⇒ 如果不先量并列率就加第三键，很可能"加了但一天都没生效"，
而且因为不报错，回测结果**一模一样**，会被误当成"验证通过"。
本项目已有一次同类事故（`--max-mv` 等参数"加了但消费方没接"）。

做法
----
复用 P01 官方组装链，传一个只做记录的 `CandidateStudy` 子类
（`reuses_entries=False` 即 name="base"，其 `record()` 会把**每个候选的完整 rank 元组**
连同 day/code 一起记下来，且该子类不落盘、不做冻结校验）。

⚠ 该模式下执行路径变成「每候选独立 lot」，交易数**不再是 156 笔**——
   这是预期的，本脚本**只用 rows 做排序键统计**，不看 trades。

输出
----
· 每个信号日的候选前两键是否存在并列；
· 第三键"真正参与决胜"的天数 / 笔数；
· 若第三键从不生效，则给出明确的"不要加"结论（fail-loud）。
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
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
OUT = ROOT / "artifacts"


class Probe(study.CandidateStudy):
    """只记录、不落盘、不做冻结校验的探针（name='base' ⇒ reuses_entries=False）。"""

    def __init__(self):
        super().__init__("base")

    def finish(self, *args, **kwargs):        # noqa: D102  —— 故意不写 lots/*.json
        return None


def run_probe() -> Probe:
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

    probe = Probe()
    args = frozen.frozen_args(base, overrides) + ["--out", str(OUT / "rank_probe_tmp.json")]
    previous = sys.argv
    try:
        sys.argv = [str(study.KERNEL), *args]
        code = topdown_v9.main(entry_filter=entry_filter, exit_study=exit_filter,
                               holding_rules=holding_rules, candidate_study=probe)
    finally:
        sys.argv = previous
    if code:
        raise RuntimeError(f"内核退码 {code}")
    return probe


def trading_calendar() -> list[str]:
    import pickle
    return sorted(str(k) for k in pickle.loads(CACHE.read_bytes()).keys())


def main() -> int:
    probe = run_probe()
    by_day: dict[str, list[dict]] = defaultdict(list)
    for r in probe.rows:
        by_day[r["day"]].append(r)
    print(f"[probe] 候选 {len(probe.rows)} 条 / {len(by_day)} 个交易日", flush=True)

    trades = json.loads(BASE_REPORT.read_text(encoding="utf-8"))["trades"]
    cal = trading_calendar()
    idx = {d: i for i, d in enumerate(cal)}

    # 信号日 = 买入成交日的前一交易日
    sig_days = []
    for t in trades:
        d = str(t["d"])
        if d in idx and idx[d] > 0:
            sig_days.append(cal[idx[d] - 1])
    sig_days = list(dict.fromkeys(sig_days))          # 去重保序
    print(f"[输入] {len(trades)} 笔 → {len(sig_days)} 个不同信号日", flush=True)

    stats = dict(days=0, single=0, multi=0,
                 tie_top2=0,          # 多候选且**前两键存在并列**（第三键可参与决胜）
                 tie_top2_examples=[],
                 top2_unique=0,       # 多候选但前两键已唯一分出胜负（第三键不参与）
                 top3_tie=0)          # 三键全并列（无法区分）
    for day in sig_days:
        cs = by_day.get(day, [])
        if not cs:
            continue
        stats["days"] += 1
        if len(cs) == 1:
            stats["single"] += 1
            continue
        stats["multi"] += 1
        top2 = [tuple(r["rank"][:2]) for r in cs]
        uniq2 = set(top2)
        if len(uniq2) < len(top2):
            stats["tie_top2"] += 1
            if len(stats["tie_top2_examples"]) < 8:
                dup = max(uniq2, key=lambda k: top2.count(k))
                grp = [r for r in cs if tuple(r["rank"][:2]) == dup]
                stats["tie_top2_examples"].append(dict(
                    day=day, n=len(cs), tie_n=len(grp),
                    codes=[r["code"] for r in grp],
                    top2=list(dup)))
        else:
            stats["top2_unique"] += 1
        full = [tuple(r["rank"][:3]) for r in cs]
        if len(set(full)) < len(full):
            stats["top3_tie"] += 1

    print("\n===== 排序第三键能否生效（按信号日）=====", flush=True)
    print(f"  参与统计的信号日      : {stats['days']}", flush=True)
    print(f"  单候选（第三键无效）  : {stats['single']}", flush=True)
    print(f"  多候选                : {stats['multi']}", flush=True)
    print(f"  ├ 前两键已唯一分胜负  : {stats['top2_unique']}"
          f"  ⇒ 第三键**不参与**", flush=True)
    print(f"  └ 前两键存在并列      : {stats['tie_top2']}"
          f"  ⇒ 第三键**参与决胜**", flush=True)
    print(f"  三键全并列（同分）    : {stats['top3_tie']}", flush=True)

    if stats["multi"]:
        p = 100 * stats["tie_top2"] / stats["multi"]
        print(f"\n  多候选日里第三键真正参与的比例: {p:.1f}%", flush=True)
        if stats["tie_top2"] == 0:
            print("  ⚠ 结论：第三键**一天都不会生效** ⇒ 加了等于没加（字典序比较被前两键完全截断）。",
                  flush=True)
    for ex in stats["tie_top2_examples"]:
        print("   并列示例:", json.dumps(ex, ensure_ascii=False), flush=True)

    (OUT / "rank_tiebreak_stats.json").write_text(
        json.dumps(stats, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n[产物] artifacts/rank_tiebreak_stats.json", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
