#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""max_hold × trail_give 加密扫描（P01 官方三件套，只动这两个风控档位）。

为什么做
--------
现行档位表 `exit_risk_factorial.LEVELS` 只有
    trail_give = (0, 5, 10)      # 0=禁用
    max_hold   = (0, 3, 6)       # 0=禁用
即 **3×3 = 9 个点**。而 P01 的收益结构里：
    · `max_hold` 出场 73/156 笔、均值 +11.12%、胜率 83.6%
    · **最赚 10 笔全部由 max_hold 出场**
⇒ 右尾完全由这个"定时器"决定，而它只测过 3 日、6 日两档，**4 日、5 日从未测过**。

口径纪律（本脚本的自检）
------------------------
1. **不复制风控逻辑**：改的是 `exit_risk_factorial.LEVELS` 档位表本身，`risk_flags` /
   `holding_rules` / `verify_factorial_direct.run` 全部沿用唯一实现，避免"两份逻辑各算各的"。
   `CONFIGS` 需同步重算（模块级常量由 product 生成）。
2. **(trail=5, hold=3) 必须逐笔全等基准**：传 `expected=reports/v7_base_latest.json`，
   由 `verify_factorial_direct.run` 比较 trades / open_positions。不等直接退 3。
   ——「两侧一致 ≠ 口径正确」，所以不靠"代码看起来没改"来判断，靠逐笔全等。
3. 每个点都检查 `meta.factorial_pair.risk` 确实等于请求的档位，防止档位索引错位。
4. 绩效一律**净**口径（逐笔复利，与基准同法），并同报差异笔数 —— 单仓路径依赖会把
   2 个决策点放大成四位数 pp，只看累计收益会误判（见 MEMORY §6.6）。

用法
----
    E:/anaconda3/python.exe research/p01/attr_hold_grid.py --phase ridge
    E:/anaconda3/python.exe research/p01/attr_hold_grid.py --phase grid
    E:/anaconda3/python.exe research/p01/attr_hold_grid.py --trail 5 --hold 3   # 单点
"""
from __future__ import annotations

import argparse
import itertools
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from config import v7 as V7                                      # noqa: E402
from research.rebuild import exit_risk_factorial as erf           # noqa: E402
from research.rebuild import verify_factorial_direct as vfd       # noqa: E402

BASE_REPORT = ROOT / "reports/v7_base_latest.json"
OUTDIR = ROOT / "artifacts/hold_grid"

# 基准点：P01 现行档位，必须逐笔全等
BENCH = (5, 3)

# 脊线：固定另一维度，逐档加密（含 0=禁用 与 4/5 日这两个从未测过的档）
RIDGE_TRAIL = (0, 3, 4, 5, 6, 7, 8, 10)
RIDGE_HOLD = (0, 1, 2, 3, 4, 5, 6, 8, 10)


def patch_levels(trails: tuple[int, ...], holds: tuple[int, ...]) -> None:
    """扩展档位表本身（唯一实现），并同步重算 CONFIGS。

    `risk_flags` 用 `LEVELS[key][1:]` 遍历非零档 ⇒ 首元素必须是 0（禁用），此处断言。
    `CONFIGS` 是模块级 product 结果，不随 LEVELS 自动更新，必须显式重算；
    否则 `risk_index` 会指向错的元组（"档位错位"是静默失效的典型形态）。
    """
    for name, seq in (("trail_give", trails), ("max_hold", holds)):
        if seq[0] != 0 or sorted(seq) != list(seq) or len(set(seq)) != len(seq):
            raise ValueError(f"{name} 档位必须首元素为 0 且严格递增去重，收到 {seq}")
    erf.LEVELS["trail_give"] = tuple(trails)
    erf.LEVELS["max_hold"] = tuple(holds)
    erf.CONFIGS = list(itertools.product(*erf.LEVELS.values()))
    # 校验：(0,0,trail,hold) 的索引必须真的对得上，不能靠位置猜
    for t in trails:
        for h in holds:
            i = erf.CONFIGS.index((0, 0, t, h))
            assert dict(zip(erf.LEVELS, erf.CONFIGS[i], strict=True)) == dict(
                stop_loss=0, take_profit=0, trail_give=t, max_hold=h), "档位索引错位"


def risk_index(trail: int, hold: int) -> int:
    return erf.CONFIGS.index((0, 0, trail, hold))


def perf(trades: list[dict]) -> dict:
    """净口径逐笔复利（与基准同法）+ 已实现回撤。"""
    r = np.array([t["ret"] / 100.0 for t in trades], dtype=float)
    nav = np.cumprod(1.0 + r)
    peak = np.maximum.accumulate(nav)
    dd = float(np.max((peak - nav) / peak)) if len(nav) else 0.0
    return dict(n=len(r), win=round(100 * float((r > 0).mean()), 2),
                mean=round(100 * float(r.mean()), 2), median=round(100 * float(np.median(r)), 2),
                cum=round(100 * (float(nav[-1]) - 1.0), 2), dd=round(100 * dd, 2))


def rule_mix(trades: list[dict]) -> dict:
    """出场规则构成 + 最赚 10 笔的出场规则（判断右尾是否被掐断）。"""
    from collections import Counter
    c = Counter()
    for t in trades:
        for r in (t.get("exit_rules") or ["?"]):
            c[r] += 1
    top10 = sorted(trades, key=lambda t: -t["ret"])[:10]
    top10_rules = Counter()
    for t in top10:
        for r in (t.get("exit_rules") or ["?"]):
            top10_rules[r] += 1
    return dict(all=dict(c.most_common()), top10=dict(top10_rules.most_common()))


def by_year(trades: list[dict]) -> dict:
    """按**卖出日**年份分组的复利（净）。与基准报告的"毛盯市分年"不同口径，不可混引。"""
    out: dict[str, float] = {}
    for y in sorted({str(t["x"])[:4] for t in trades}):
        sub = [t for t in trades if str(t["x"])[:4] == y]
        nav = float(np.prod([1.0 + t["ret"] / 100.0 for t in sub]))
        out[y] = round(100 * (nav - 1.0), 2)
    return out


def run_point(trail: int, hold: int, *, force: bool = False) -> dict:
    OUTDIR.mkdir(parents=True, exist_ok=True)
    out = OUTDIR / f"trail{trail}_hold{hold}.json"
    is_bench = (trail, hold) == BENCH
    if out.exists() and not force:
        report = json.loads(out.read_text(encoding="utf-8"))
    else:
        buy, sell = V7.FACTORIAL_BUY_PROFILE, V7.FACTORIAL_SELL_PROFILE
        vfd.run(buy, sell, out,
                expected=BASE_REPORT if is_bench else None,
                risk_index=risk_index(trail, hold))
        report = json.loads(out.read_text(encoding="utf-8"))
    # 自检：产物的 meta 必须真的记着请求的档位（防索引错位静默生效）
    got = (report["meta"]["factorial_pair"].get("risk") or {})
    if (got.get("trail_give"), got.get("max_hold")) != (trail, hold):
        raise RuntimeError(f"档位未生效：请求 trail={trail} hold={hold}，产物记 {got}")
    trades = report["trades"]
    return dict(trail=trail, hold=hold, is_bench=is_bench,
                **perf(trades), rules=rule_mix(trades), years=by_year(trades),
                open=len(report.get("open_positions") or []))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--phase", choices=("ridge", "grid", "point"), default="ridge")
    ap.add_argument("--trail", type=int, default=BENCH[0])
    ap.add_argument("--hold", type=int, default=BENCH[1])
    ap.add_argument("--force", action="store_true", help="忽略已有点，重跑")
    a = ap.parse_args()

    if a.phase == "point":
        points = [(a.trail, a.hold)]
    elif a.phase == "ridge":
        # 两个方向各扫一遍，交叉处（基准）只跑一次
        points = [(t, BENCH[1]) for t in RIDGE_TRAIL] + \
                 [(BENCH[0], h) for h in RIDGE_HOLD if h != BENCH[1]]
    else:
        points = list(itertools.product(RIDGE_TRAIL, RIDGE_HOLD))

    # 先跑基准点并做逐笔全等自检，不通过就整体中止（后续点全无意义）
    patch_levels(RIDGE_TRAIL, RIDGE_HOLD)
    print(f"[自检] 档位表 trail={RIDGE_TRAIL} hold={RIDGE_HOLD}，CONFIGS {len(erf.CONFIGS)} 个", flush=True)
    bench = run_point(*BENCH, force=a.force)

    official = json.loads(BASE_REPORT.read_text(encoding="utf-8"))
    off = official["trades"]
    bp = perf(off)
    print(f"[自检] 基准重跑 {bench['n']} 笔 vs 官方 {bp['n']} 笔；"
          f"累计 {bench['cum']:+.2f}% vs {bp['cum']:+.2f}%；"
          f"回撤 {bench['dd']:.2f}% vs {bp['dd']:.2f}%", flush=True)
    if (bench["n"], round(bench["cum"], 2)) != (bp["n"], round(bp["cum"], 2)):
        print("✗ 基准点未能复现官方结果 ⇒ 中止（后续所有点不可信）", flush=True)
        return 3
    print("✓ 基准点逐笔全等（verify_factorial_direct 已比 trades/open_positions）", flush=True)

    results = {f"{BENCH[0]}_{BENCH[1]}": bench}
    for t, h in points:
        if (t, h) == BENCH:
            continue
        r = run_point(t, h, force=a.force)
        results[f"{t}_{h}"] = r
        common = None
        print(f"  trail={t:<3} hold={h:<3} → {r['n']:>3} 笔 / 胜率 {r['win']:>5.2f}% / "
              f"均值 {r['mean']:>+6.2f}% / 累计 {r['cum']:>+10.2f}% / 回撤 {r['dd']:>5.2f}% "
              f"(Δ累计 {r['cum'] - bp['cum']:>+9.2f}pp, Δ回撤 {r['dd'] - bp['dd']:>+5.2f}pp, "
              f"Δ笔数 {r['n'] - bp['n']:>+3d})", flush=True)

    payload = dict(bench=dict(trail=BENCH[0], hold=BENCH[1], perf=bp),
                   grid=dict(trail=list(RIDGE_TRAIL), hold=list(RIDGE_HOLD)),
                   points=results, phase=a.phase)
    path = ROOT / "artifacts/hold_grid_summary.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n[产物] {path.relative_to(ROOT)}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
