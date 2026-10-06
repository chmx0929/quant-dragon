#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""滚动窗口样本外检验 —— 「72 配置择优」到底有没有预测力？

为什么要做这一步
----------------
`scripts/backtest_portfolio.py` 在**同一段历史**上一次性网格搜索出 72 个配置，
然后报出第 1 名（+82.6%）。这正是审计**陷阱 137** 里点名的问题：
**「取第 1 名」在任何参数网格里都必然发生**，它没有预测力。

本脚本把「选择」和「验证」在**时间上分开**：只用过去的信息（IS）挑配置，
把它原封不动地应用到未来（OOS），再看结果。

两种协议
--------
- **A 单次留出（holdout）**：前 60% 交易日做 IS，后 40% 做 OOS。
  最直观：「2024-01~2025-07 上选出最优，2025-07~2026-09 表现如何？」
- **B 滚动窗口（rolling walk-forward）**：IS 250 日 / OOS 63 日 / 步长 63 日，
  共 6 个窗口，每窗独立重选。**同时报告「每窗选中的配置是否稳定」** ——
  若每窗冠军都不一样，说明选择本身在拟合噪声。

关键统计量
----------
- **OOS 分位**：IS 冠军在 OOS 72 个配置里的排名分位。**无预测力时期望 ≈ 50%**。
- **Spearman(IS 排名, OOS 排名)**：跨期排名相关性。**无预测力时期望 ≈ 0**。
- 拼接资金曲线：各窗 OOS 收益连乘，与「买入持有上证」「配置中位数」对比。

为什么不需要重跑仿真
--------------------
`simulate()` 输出的 `equity_curve` 是**按日归一化到 100 的净值序列**，
且策略无未来函数、配置在窗口内固定 ⇒ 任意子区间的收益就是
`eq[b-1] / eq[a-1] - 1`。所以直接切已有曲线即可，不必重算 72 × 6 次。

局限（必须写进报告）
--------------------
1. **切换配置时的持仓不连续**：窗口边界处假定可以无成本换仓。持仓期 ≤5 日、
   窗口 ≥63 日，影响小但不为零。
2. **窗口数少**：665 个交易日最多切 6 个滚动窗口，统计效力有限 ——
   所以报告同时给单次留出协议 A 作为交叉验证。
3. **成分股前视偏差仍在**（`ths_member` 用当前成分），绝对收益不可信，
   本脚本只做**相对比较**。

用法
----
  E:/anaconda3/python.exe scripts/backtest_walkforward.py
"""
from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config.settings import DATA_DIR  # noqa: E402

RESULT_DIR = DATA_DIR / "backtest"
SRC = RESULT_DIR / "portfolio_20240101_20260929.json"
OUT = RESULT_DIR / "walkforward_20240101_20260929.json"

# 滚动窗口参数
IS_LEN = 250          # 样本内长度（≈1 年交易日）
OOS_LEN = 63          # 样本外长度（≈1 季度）
STEP = 63             # 每次前进的步长
HOLDOUT_FRAC = 0.60   # 协议 A 的 IS 占比


# ---------------------------------------------------------------- 工具

def _ret(eq: list[float], a: int, b: int) -> float:
    """净值序列上 [a, b) 区间的收益（a=0 时以 100 为基准）。"""
    if b <= a:
        return 0.0
    base = eq[a - 1] if a > 0 else 100.0
    return eq[b - 1] / base - 1


def _ranks(xs: list[float]) -> list[float]:
    """平均秩（处理并列），返回与输入同序的秩列表。"""
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    rk = [0.0] * len(xs)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and xs[order[j + 1]] == xs[order[i]]:
            j += 1
        avg = (i + j) / 2 + 1          # 1-based 平均秩
        for k in range(i, j + 1):
            rk[order[k]] = avg
        i = j + 1
    return rk


def _spearman(a: list[float], b: list[float]) -> float:
    """Spearman 秩相关（无 scipy 依赖）：即两组秩的 Pearson。"""
    if len(a) < 3:
        return 0.0
    ra, rb = _ranks(a), _ranks(b)
    ma, mb = sum(ra) / len(ra), sum(rb) / len(rb)
    num = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    da = sum((x - ma) ** 2 for x in ra) ** 0.5
    db = sum((y - mb) ** 2 for y in rb) ** 0.5
    return num / (da * db) if da and db else 0.0


def _pct_rank(xs: list[float], v: float) -> float:
    """v 在 xs 中的分位（0~100，越大越好）。"""
    if not xs:
        return 50.0
    below = sum(1 for x in xs if x < v)
    equal = sum(1 for x in xs if x == v)
    return 100.0 * (below + 0.5 * equal) / len(xs)


def _drawdown(eq: list[float]) -> float:
    peak, mdd = eq[0] if eq else 1.0, 0.0
    for e in eq:
        peak = max(peak, e)
        mdd = max(mdd, 1 - e / peak if peak > 0 else 0.0)
    return mdd


def _calmar(eq: list[float], n_days: int) -> float:
    """区间收益 / 区间最大回撤（不年化，只用于同一窗口内排序）。"""
    r = _ret(eq, 0, n_days)
    dd = _drawdown(eq[:n_days])
    return r / dd if dd > 1e-9 else (r * 100 if r > 0 else 0.0)


def _label(cfg: dict) -> str:
    sl = f"{cfg['stop_loss'] * 100:.0f}%止损" if cfg.get("stop_loss") else "无止损"
    env = "仅up/range" if len(cfg.get("allowed_regimes") or []) == 2 else "全环境"
    return (f"{cfg['source']} | 仓{cfg['max_pos']} 敞{cfg['per_theme']} | {sl} | {env}")


def _slab(curve: list[float], a: int, b: int) -> list[float]:
    """把 [a, b) 段净值重新归一到 100（用于画拼接曲线）。"""
    base = curve[a - 1] if a > 0 else 100.0
    return [100.0 * v / base for v in curve[a:b]]


def _stitch(segs: list[list[float]]) -> list[float]:
    """把若干段净值首尾相连（每段已归一到 100）。"""
    out: list[float] = []
    lvl = 100.0
    for s in segs:
        out.extend([lvl * v / 100.0 for v in s])
        lvl = out[-1] if out else lvl
    return out


def _summarize(eq: list[float], n_days: int) -> dict:
    r = _ret(eq, 0, n_days)
    y = n_days / 244.0
    return {
        "return_pct": round(100 * r, 2),
        "cagr_pct": round(100 * ((1 + r) ** (1 / y) - 1), 2) if y > 0 and r > -1 else 0.0,
        "max_drawdown_pct": round(100 * _drawdown(eq[:n_days]), 2),
        "calmar": round(_calmar(eq, n_days), 3),
    }


# ---------------------------------------------------------------- 主流程

def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    if not SRC.exists():
        print(f"[wf] 缺少组合层回测结果：{SRC}", file=sys.stderr)
        print("[wf] 请先跑 scripts/backtest_portfolio.py", file=sys.stderr)
        return 1

    d = json.loads(SRC.read_text(encoding="utf-8"))
    dates = d["dates"]
    n = len(dates)
    grid = d["grid"]
    bench = d["benchmark_curve"]
    print(f"[wf] 载入 {len(grid)} 个配置 / {n} 个交易日 {dates[0]}~{dates[-1]}", file=sys.stderr)

    # 预取：每个配置的净值序列 + 标签
    curves = [g["equity_curve"] for g in grid]
    labels = [_label(g["cfg"]) for g in grid]

    # ============================================================ 协议 A：单次留出
    cut = int(n * HOLDOUT_FRAC)
    print(f"[wf] 协议A 单次留出：IS [0,{cut}) OOS [{cut},{n}) "
          f"（{dates[0]}~{dates[cut-1]} | {dates[cut]}~{dates[-1]}）", file=sys.stderr)

    # IS 指标：Calmar 与 总收益 两套准则都跑，看结论是否稳健
    # 「全局最优」= 用全样本挑出来的那个（即组合层报告里报的 +82.6% 冠军），作对照项
    gb_i = max(range(len(grid)), key=lambda i: _ret(curves[i], 0, n))
    gb_label = labels[gb_i]
    gb_oos = _ret(curves[gb_i], cut, n)

    holdout = {}
    for crit_name, key in (("calmar", lambda cc: _calmar(cc, cut)),
                           ("return", lambda cc: _ret(cc, 0, cut))):
        is_vals = [key(cc) for cc in curves]
        oos_vals = [_ret(cc, cut, n) for cc in curves]
        best_i = max(range(len(grid)), key=lambda i: (is_vals[i], labels[i]))
        holdout[crit_name] = {
            "criterion": crit_name,
            "chosen": labels[best_i],
            "is_metric": round(is_vals[best_i], 4),
            "is_rank": int(sorted(is_vals, reverse=True).index(is_vals[best_i]) + 1),
            "oos_return_pct": round(100 * oos_vals[best_i], 2),
            "oos_pct_rank": round(_pct_rank(oos_vals, oos_vals[best_i]), 1),
            "oos_rank": int(sorted(oos_vals, reverse=True).index(oos_vals[best_i]) + 1),
            "oos_median_pct": round(100 * statistics.median(oos_vals), 2),
            "oos_benchmark_pct": round(100 * _ret(bench, cut, n), 2),
            "oos_n_positive": sum(1 for v in oos_vals if v > 0),
            "spearman_is_oos": round(_spearman(is_vals, oos_vals), 3),
            "global_best": gb_label,
            "global_best_oos_pct": round(100 * gb_oos, 2),
            "global_best_oos_pct_rank": round(_pct_rank(oos_vals, gb_oos), 1),
        }
        print(f"[wf]   准则={crit_name:6s} 选中 {labels[best_i]}"
              f" → OOS {100*oos_vals[best_i]:+.2f}%"
              f"（分位 {holdout[crit_name]['oos_pct_rank']}%，"
              f"中位 {100*statistics.median(oos_vals):+.2f}%，"
              f"基准 {100*_ret(bench, cut, n):+.2f}%）", file=sys.stderr)
    print(f"[wf]   对照：全样本最优 {gb_label} → OOS {100*gb_oos:+.2f}%"
          f"（分位 {_pct_rank([_ret(cc, cut, n) for cc in curves], gb_oos)}%）", file=sys.stderr)

    # ============================================================ 协议 B：滚动窗口
    windows = []
    a = 0
    while a + IS_LEN + OOS_LEN <= n:
        windows.append((a, a + IS_LEN, a + IS_LEN + OOS_LEN))
        a += STEP
    if not windows:      # 退化保护：至少切一刀
        a = max(0, n - IS_LEN - OOS_LEN)
        windows.append((a, a + IS_LEN, n))
    print(f"[wf] 协议B 滚动窗口 {len(windows)} 个（IS {IS_LEN} 日 / OOS {OOS_LEN} 日 / 步长 {STEP}）",
          file=sys.stderr)

    roll = []
    seg_sel, seg_med, seg_bench = [], [], []
    for wi, (a, b, c) in enumerate(windows, 1):
        is_vals = [_calmar(curve[a:b], b - a) for curve in curves]
        oos_vals = [_ret(curve, b, c) for curve in curves]
        best_i = max(range(len(grid)), key=lambda i: (is_vals[i], labels[i]))
        med = statistics.median(oos_vals)
        roll.append({
            "window": wi,
            "is": [dates[a], dates[b - 1]],
            "oos": [dates[b], dates[c - 1]],
            "chosen": labels[best_i],
            "is_calmar": round(is_vals[best_i], 3),
            "oos_return_pct": round(100 * oos_vals[best_i], 2),
            "oos_pct_rank": round(_pct_rank(oos_vals, oos_vals[best_i]), 1),
            "oos_rank": int(sorted(oos_vals, reverse=True).index(oos_vals[best_i]) + 1),
            "oos_median_pct": round(100 * med, 2),
            "oos_benchmark_pct": round(100 * _ret(bench, b, c), 2),
            "oos_n_positive": sum(1 for v in oos_vals if v > 0),
            "spearman_is_oos": round(_spearman(is_vals, oos_vals), 3),
        })
        seg_sel.append(_slab(curves[best_i], b, c))
        # 中位基准不做「线性爬升」的伪造路径 —— 窗口内保持 100，窗口末跳到 100*(1+med)，
        # 诚实显示「该窗口的收益是在期末一次性结算的」。
        w = c - b
        seg_med.append([100.0] * (w - 1) + [100.0 * (1 + med)])
        seg_bench.append(_slab(bench, b, c))
        print(f"[wf]   W{wi} IS {dates[a]}~{dates[b-1]} OOS {dates[b]}~{dates[c-1]}"
              f" → {labels[best_i]}"
              f" OOS {100*oos_vals[best_i]:+.2f}% 分位 {roll[-1]['oos_pct_rank']}%"
              f"（中位 {100*med:+.2f}% 基准 {100*_ret(bench,b,c):+.2f}%）", file=sys.stderr)

    wf_curve = _stitch(seg_sel)
    med_curve = _stitch(seg_med)
    bench_curve = _stitch(seg_bench)

    # ★ 最重要的对照：**完全不选**，把「结构结论配置」固定住套到每个 OOS 窗口。
    #   若它与「每窗重选」差不多，说明**选择本身没有贡献**，收益全来自
    #   那 4 个有单调边际的结构旋钮（B0 / 敞1 / 无止损 / 仅up+range）。
    gb_cfg_i = max(range(len(grid)), key=lambda i: _ret(curves[i], 0, n))
    fixed_segs = [_slab(curves[gb_cfg_i], b, c) for (a, b, c) in windows]
    fixed_curve = _stitch(fixed_segs)

    # ★★ 真正合法的那一个：**只用第一个 IS 窗口选一次，之后永不重选**。
    #     IS 与全部 OOS 无任何重叠 ⇒ 完全无后见之明。
    #     这是「选 vs 不选 vs 反复选」三者里唯一可以直接当结论用的协议。
    a0, b0 = windows[0][0], windows[0][1]
    once_i = max(range(len(grid)), key=lambda i: (_calmar(curves[i][a0:b0], b0 - a0), labels[i]))
    once_segs = [_slab(curves[once_i], b, c) for (a, b, c) in windows]
    once_curve = _stitch(once_segs)
    once_wins = [{"window": k + 1,
                  "oos_return_pct": round(100 * _ret(curves[once_i], b, c), 2),
                  "oos_median_pct": round(100 * statistics.median(
                      [_ret(cc, b, c) for cc in curves]), 2),
                  "oos_benchmark_pct": round(100 * _ret(bench, b, c), 2)}
                 for k, (a, b, c) in enumerate(windows)]

    oos_days = len(wf_curve)

    pcts = [w["oos_pct_rank"] for w in roll]
    rhos = [w["spearman_is_oos"] for w in roll]
    chosen = [w["chosen"] for w in roll]

    # ---- 拆旋钮：选中的配置在哪些维度上变了、哪些不变（区分「结构性」与「噪声」）----
    dims = ["source", "max_pos", "per_theme", "stop_loss", "allowed_regimes"]
    dim_analysis = {}
    for dim in dims:
        vals = []
        for w in roll:
            v = grid[labels.index(w["chosen"])]["cfg"].get(dim)
            if dim == "stop_loss":
                vals.append("无" if v is None else f"{v * 100:.0f}%")
            elif isinstance(v, list):
                vals.append("/".join(v))
            else:
                vals.append(str(v))
        dim_analysis[dim] = {"distinct": len(set(vals)), "values": sorted(set(vals))}

    # ---- 安慰剂：每窗「闭眼随机选一个配置」，看真实选择落在什么分位 ----
    import random as _rnd
    n_placebo = 2000
    rng = _rnd.Random(20260930)
    wrets = [[_ret(cc, b, c) for cc in curves] for (a, b, c) in windows]
    # wpcts[k][i] = 配置 i 在第 k 个 OOS 窗口里的分位（越大越好）
    wpcts = [[_pct_rank(wrets[k], wrets[k][i]) for i in range(len(grid))]
             for k in range(len(windows))]
    placebo_ret, placebo_pct = [], []
    for _ in range(n_placebo):
        picks = [rng.randrange(len(grid)) for _ in windows]
        lvl = 1.0
        for k, pi in enumerate(picks):
            lvl *= (1 + wrets[k][pi])
        placebo_ret.append(lvl - 1)
        placebo_pct.append(statistics.mean(wpcts[k][pi] for k, pi in enumerate(picks)))
    actual_ret = wf_curve[-1] / 100.0 - 1
    actual_pct = statistics.mean(pcts)
    placebo_ret.sort()
    placebo_pct.sort()

    def _p_ge(vals, v):
        """单侧 p 值：随机选择 >= 实际值的比例。"""
        return (sum(1 for x in vals if x >= v) + 1) / (len(vals) + 1)

    placebo = {
        "n": n_placebo,
        "seed": 20260930,
        "ret_mean_pct": round(100 * statistics.mean(placebo_ret), 2),
        "ret_median_pct": round(100 * statistics.median(placebo_ret), 2),
        "ret_p90_pct": round(100 * placebo_ret[int(0.90 * len(placebo_ret))], 2),
        "ret_p95_pct": round(100 * placebo_ret[int(0.95 * len(placebo_ret))], 2),
        "actual_ret_pct": round(100 * actual_ret, 2),
        "actual_ret_p_value": round(_p_ge(placebo_ret, actual_ret), 4),
        "pct_mean": round(statistics.mean(placebo_pct), 1),
        "actual_pct": round(actual_pct, 1),
        "actual_pct_p_value": round(_p_ge(placebo_pct, actual_pct), 4),
    }
    print(f"[wf] 安慰剂（{n_placebo} 次随机选配置）：拼接收益 均值 "
          f"{placebo['ret_mean_pct']}% / 中位 {placebo['ret_median_pct']}% / "
          f"p95 {placebo['ret_p95_pct']}%；实际 {placebo['actual_ret_pct']}% "
          f"→ p = {placebo['actual_ret_p_value']}", file=sys.stderr)
    print(f"[wf] 安慰剂分位：均值 {placebo['pct_mean']}%；实际 {placebo['actual_pct']}% "
          f"→ p = {placebo['actual_pct_p_value']}", file=sys.stderr)

    roll_summary = {
        "n_windows": len(roll),
        "oos_pct_rank_mean": round(statistics.mean(pcts), 1),
        "oos_pct_rank_median": round(statistics.median(pcts), 1),
        "oos_pct_rank_min": round(min(pcts), 1),
        "oos_pct_rank_max": round(max(pcts), 1),
        "spearman_mean": round(statistics.mean(rhos), 3),
        "spearman_median": round(statistics.median(rhos), 3),
        "n_windows_beat_median": sum(1 for w in roll
                                     if w["oos_return_pct"] > w["oos_median_pct"]),
        "n_windows_beat_benchmark": sum(1 for w in roll
                                        if w["oos_return_pct"] > w["oos_benchmark_pct"]),
        "n_distinct_chosen": len(set(chosen)),
        # ★ P2-F（2026-10-06）：原先写 `key=chosen.count, reverse=True` ——
        #   频次并列时排序取决于 `set` 的迭代序（**哈希随机化 ⇒ 每进程不同**），
        #   违反纪律 7。改为「频次降序 + 配置名升序」的**唯一确定**键
        #   （配置名天然唯一，无需再补 `ts_code` 一类兜底）。
        "chosen_freq": {c: chosen.count(c) for c in
                        sorted(set(chosen), key=lambda c: (-chosen.count(c), c))},
        "dim_analysis": dim_analysis,
        "wf_selection": _summarize(wf_curve, oos_days),
        "wf_selected_once": _summarize(once_curve, oos_days),
        "wf_selected_once_label": labels[once_i],
        "wf_selected_once_windows": once_wins,
        "wf_fixed_no_selection": _summarize(fixed_curve, oos_days),
        "wf_fixed_no_selection_label": labels[gb_cfg_i],
        "wf_median": _summarize(med_curve, oos_days),
        "wf_benchmark": _summarize(bench_curve, oos_days),
        "oos_days": oos_days,
        "oos_period": [dates[windows[0][1]], dates[windows[-1][2] - 1]] if windows else [],
    }
    print(f"[wf] 滚动汇总：OOS 平均分位 {roll_summary['oos_pct_rank_mean']}%"
          f"（无预测力期望 50%）| Spearman 均值 {roll_summary['spearman_mean']}"
          f"（期望 0）| 选中配置 {roll_summary['n_distinct_chosen']} 种"
          f" | 跑赢中位 {roll_summary['n_windows_beat_median']}/{len(roll)}"
          f" | 跑赢基准 {roll_summary['n_windows_beat_benchmark']}/{len(roll)}", file=sys.stderr)
    print(f"[wf] 拼接后（OOS 全程 {roll_summary['oos_period'][0]}~{roll_summary['oos_period'][1]}）："
          f"每窗重选 {roll_summary['wf_selection']['return_pct']}% | "
          f"★选一次（{labels[once_i]}）"
          f" {roll_summary['wf_selected_once']['return_pct']}% | "
          f"后见最优固定 {roll_summary['wf_fixed_no_selection']['return_pct']}% | "
          f"中位 {roll_summary['wf_median']['return_pct']}% | "
          f"基准 {roll_summary['wf_benchmark']['return_pct']}%", file=sys.stderr)
    print(f"[wf] 选中配置的旋钮变动："
          + " | ".join(f"{k}:{v['distinct']}种" for k, v in dim_analysis.items()),
          file=sys.stderr)

    out = {
        "source": str(SRC.name),
        "dates": dates,
        "params": {"is_len": IS_LEN, "oos_len": OOS_LEN, "step": STEP,
                   "holdout_frac": HOLDOUT_FRAC},
        "n_configs": len(grid),
        "holdout": {"cut_index": cut, "cut_date": dates[cut], "by_criterion": holdout},
        "rolling": {"windows": roll, "summary": roll_summary, "placebo": placebo},
        "wf_curve": [round(v, 2) for v in wf_curve],
        "once_curve": [round(v, 2) for v in once_curve],
        "fixed_curve": [round(v, 2) for v in fixed_curve],
        "median_curve": [round(v, 2) for v in med_curve],
        "bench_curve": [round(v, 2) for v in bench_curve],
        "wf_dates": dates[windows[0][1]:windows[-1][2]] if windows else [],
    }
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[wf] → {OUT}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
