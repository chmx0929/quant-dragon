#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""★ 主路径样本外验证 —— 96 组合网格第一名，是真的稳，还是过拟合？

为什么必须做
------------
`optimize_main_path.py` 在**同一段历史**（2024-01 ~ 2026-09，666 日）上扫 96 组，
报出第 1 名。但审计**陷阱 137**已经点名：**「取第 1 名」在任何参数网格里都必然
发生，它本身没有预测力**。同一现象在 旧版 README §2.8 已被实测过：
同一几何在挂单池 1 只 vs 3 只下名次**整体翻转**（tp6/stop6·120日：+87.20% ↔ +16.59%）。

更有甚者：本次网格里第 1 名（tp4.5/stop5·120日 池3 仓10，+114.87%）与第 2/3 名
收益只差 2.5pp，但**回撤是 18.39% vs 37.16%（差一倍）** —— 这种「收益几乎并列、
风险翻倍」的并列，正是过拟合的典型征候。

协议
----
- **A 单次留出（holdout）**：前 60% 交易日 IS，后 40% OOS。
  只按 IS 区间收益、区间回撤选冠军，原样应用到 OOS。
  胜率门槛仅在有逐笔日期明细时可用，禁止使用全区间胜率。
- **B 滚动窗口**：IS 250 日 / OOS 63 日 / 步长 63 日，每窗独立重选。
  同时记录**每窗冠军是否稳定** —— 每窗都换人 ⇒ 选择本身在拟合噪声。

关键统计量
----------
- **OOS 分位**：IS 冠军在 OOS 全网格里的排名分位。**无预测力时期望 ≈ 50%**。
- **Spearman(IS 排名, OOS 排名)**：跨期排名相关性。**无预测力时期望 ≈ 0**。
- 拼接 OOS 资金曲线 vs 买入持有上证。

★ 不重跑仿真：策略无未来函数、配置在窗口内固定 ⇒ 子区间收益 =
  eq[b-1]/eq[a-1]-1（与 `backtest_walkforward.py` 的做法一致）。

局限（必须连同结论读）
----------------------
1. **窗口边界换仓不连续**：假定无成本换仓。持仓期长（均持 40~85 日）而窗口 ≥63 日，
   影响**比短线策略更大**，须在报告里如实写。
2. **窗口数少**：666 日最多切 6 个滚动窗，统计效力有限。
3. **成分股前视偏差仍在**（ths_member 用当前成分）⇒ 绝对收益不可信，只看相对。
4. 本检验是**对「择优过程」的检验**，不改变「无最优几何」这一既有结构结论。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config.settings import DATA_DIR  # noqa: E402

RESULT_DIR = DATA_DIR / "backtest"


def _sub_ret(eq: list, a: int, b: int) -> float | None:
    """归一化曲线在 [a, b) 上的收益率（%）。曲线按日归一化到 100。"""
    if not eq or a < 0 or b > len(eq) or b <= a:
        return None
    base = eq[a - 1] if a else eq[0]
    if not base:
        return None
    return (eq[b - 1] / base - 1) * 100


def _spearman(xs: list[float], ys: list[float]) -> float:
    n = len(xs)
    if n < 3:
        return 0.0

    def rank(v):
        order = sorted(range(n), key=lambda i: (-v[i], i))
        r = [0.0] * n
        pos = 0
        while pos < n:
            end = pos + 1
            while end < n and v[order[end]] == v[order[pos]]:
                end += 1
            for i in order[pos:end]:
                r[i] = (pos + 1 + end) / 2
            pos = end
        return r

    rx, ry = rank(xs), rank(ys)
    mx, my = sum(rx) / n, sum(ry) / n
    num = sum((rx[i] - mx) * (ry[i] - my) for i in range(n))
    dx = math.sqrt(sum((rx[i] - mx) ** 2 for i in range(n)))
    dy = math.sqrt(sum((ry[i] - my) ** 2 for i in range(n)))
    return num / (dx * dy) if dx and dy else 0.0


def _window_row(row: dict, a: int, b: int) -> dict:
    """只用窗口内曲线/已完成交易生成择优字段；全期汇总不参与选择。"""
    eq = row["equity_curve"]
    base = eq[a - 1] if a else eq[0]
    peak, dd = base, 0.0
    for value in eq[a:b]:
        peak = max(peak, value)
        dd = max(dd, (1 - value / peak) * 100) if peak > 0 else dd
    trades = [t for t in row.get("trades", [])
              if a <= t["entry_idx"] <= t["exit_idx"] < b]
    win = 100 * sum(t["ret"] > 0 for t in trades) / len(trades) if trades else None
    return {**row, "ret": _sub_ret(eq, a, b), "win": win, "dd": dd}


def _select(rows: list[dict], *, min_win: float | None = None) -> dict | None:
    """IS 收益优先、IS 回撤次之、唯一 code 兜底；门槛不满足不放宽。"""
    ok = [r for r in rows if r["ret"] is not None and math.isfinite(r["ret"])]
    if min_win is not None:
        ok = [r for r in ok if r["win"] is not None and r["win"] >= min_win]
    if not ok:
        return None
    ok.sort(key=lambda r: (-r["ret"], r["dd"], r["code"]))
    return {**ok[0], "relaxed": False}


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="主路径网格的样本外验证")
    ap.add_argument("--grid", default=str(RESULT_DIR / "main_path_grid_curves.json"))
    ap.add_argument("--min-win", type=float, default=None,
                    help="可选 IS 胜率门槛；输入须含 trades 的 entry_idx/exit_idx/ret")
    ap.add_argument("--is-frac", type=float, default=0.6)
    ap.add_argument("--is-days", type=int, default=250)
    ap.add_argument("--oos-days", type=int, default=63)
    ap.add_argument("--step", type=int, default=63)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    if not 0 < args.is_frac < 1 or min(args.is_days, args.oos_days, args.step) <= 0:
        ap.error("is-frac 须在 (0,1)，窗口和步长须为正数")

    d = json.loads(Path(args.grid).read_text(encoding="utf-8"))
    rows0 = d["results"]
    if not rows0:
        ap.error("网格结果为空")
    if args.min_win is not None and any("trades" not in r for r in rows0):
        ap.error("胜率门槛需要逐笔 IS 交易明细；全期 trade_win_pct 含测试期信息，禁止代用")
    if "equity_curve" not in rows0[0]:
        print("[wf] 网格文件不含 equity_curve，请用 --save-curves 重跑", file=sys.stderr)
        return 2
    dates = d.get("dates")
    if not dates:
        # 曲线长度即交易日数；dates 可选
        n = len(rows0[0]["equity_curve"])
        dates = [str(i) for i in range(n)]
    n = len(dates)
    if n < 2 or not 1 <= int(n * args.is_frac) < n:
        ap.error("交易日不足以划分 IS/OOS")
    if any(len(r["equity_curve"]) != n or
           any(not math.isfinite(v) or v <= 0 for v in r["equity_curve"]) for r in rows0):
        ap.error("曲线长度须与 dates 一致，且净值须为有限正数")
    # 唯一 code：给每组一个稳定标识（用于 tiebreak 与日志）
    for r in rows0:
        r["code"] = (f"{r['label']}|pool{r['plan_per_theme']}|pos{r['max_pos']}")
    print(f"[wf] 网格 {len(rows0)} 组 × {n} 交易日", file=sys.stderr)

    bench = d.get("benchmark_index_pct")

    # ---------------- 协议 A：单次留出 ----------------
    split = int(n * args.is_frac)
    is_rows, oos_rows = [], []
    for r in rows0:
        is_rows.append(_window_row(r, 0, split))
        oos_rows.append(_window_row(r, split, n))

    champ = _select(is_rows, min_win=args.min_win)
    if champ is None:
        ap.error("IS 内没有符合门槛的配置；不使用 OOS 信息放宽门槛")
    oos_sorted = sorted([x for x in oos_rows if x["ret"] is not None],
                        key=lambda x: (-x["ret"], x["code"]))
    oos_rank = next((i for i, x in enumerate(oos_sorted) if x["code"] == champ["code"]), None)
    oos_pct = (100 * oos_rank / max(len(oos_sorted) - 1, 1)) if oos_rank is not None else None
    sp = _spearman([x["ret"] if x["ret"] is not None else 0 for x in is_rows],
                   [x["ret"] if x["ret"] is not None else 0 for x in oos_rows])
    med_oos = sorted([x["ret"] for x in oos_rows if x["ret"] is not None])
    oos_med = med_oos[len(med_oos) // 2] if med_oos else None

    # ---------------- 协议 B：滚动窗口 ----------------
    windows = []
    a = 0
    while a + args.is_days + args.oos_days <= n:
        isa, isb = a, a + args.is_days
        oosa, oosb = isb, isb + args.oos_days
        iw, ow = [], []
        for r in rows0:
            iw.append(_window_row(r, isa, isb))
            ow.append(_window_row(r, oosa, oosb))
        c = _select(iw, min_win=args.min_win)
        if c is None:
            a += args.step
            continue
        o = next((x for x in ow if x["code"] == c["code"]), None)
        osorted = sorted([x for x in ow if x["ret"] is not None],
                         key=lambda x: (-x["ret"], x["code"]))
        orank = next((i for i, x in enumerate(osorted) if x["code"] == c["code"]), None)
        opct = (100 * orank / max(len(osorted) - 1, 1)) if orank is not None else None
        windows.append({
            "is": [dates[isa], dates[isb - 1]],
            "oos": [dates[oosa], dates[oosb - 1]],
            "champ": c["code"], "champ_is_ret": round(c["ret"], 2) if c["ret"] is not None else None,
            "champ_oos_ret": round(o["ret"], 2) if o and o["ret"] is not None else None,
            "champ_oos_pct": round(opct, 1) if opct is not None else None,
            "oos_best": osorted[0]["code"] if osorted else None,
            "oos_median": round(sorted([x["ret"] for x in ow if x["ret"] is not None])[
                len(osorted) // 2], 2) if osorted else None,
            "relaxed": c.get("relaxed", False),
        })
        a += args.step

    champs = [w["champ"] for w in windows]
    uniq = len(set(champs))
    oos_pcts = [w["champ_oos_pct"] for w in windows if w["champ_oos_pct"] is not None]
    avg_pct = sum(oos_pcts) / len(oos_pcts) if oos_pcts else None

    # ---------------- 两个候选的正面对照 ----------------
    # 候选1 = 网格收益第一（本次：tp4.5/stop5·120日 池3 仓10）
    # 候选2 = 稳健型（线下现行几何 + 低回撤：tp6/stop6·120日 池1 仓10）
    cands = {}
    for tag, pred in (
        ("grid_best", lambda r: r["label"] == "tp4.5/stop5·120日"
                                and r["plan_per_theme"] == 3 and r["max_pos"] == 10),
        ("robust", lambda r: r["label"] == "tp6/stop6·120日"
                             and r["plan_per_theme"] == 1 and r["max_pos"] == 10),
    ):
        m = next((r for r in rows0 if pred(r)), None)
        if m is None:
            continue
        eq = m["equity_curve"]

        def _seg(i0, i1):
            v = _sub_ret(eq, i0, i1)
            return round(v, 2) if v is not None else None

        # 分年度：dates 未必是 YYYYMMDD（可能回退成序号），统一按「日历年度」解析；
        # 解析不出年份时，退回按 244 交易日一块切，保证输出仍可用。
        by_year: dict[str, float] = {}
        yr_idx: dict[str, list[int]] = {}
        parsed = all(len(str(x)) == 8 and str(x).isdigit() for x in dates)
        if parsed:
            for i, ds in enumerate(dates):
                yr_idx.setdefault(str(ds)[:4], []).append(i)
        else:
            for i in range(n):
                yr_idx.setdefault(f"block{i // 244}", []).append(i)
        for y, idxs in sorted(yr_idx.items()):
            by_year[y] = _seg(idxs[0], idxs[-1] + 1)

        # ★ 滚动 12 个月（244 交易日）窗口收益：步长 20 日。
        #   为什么需要：「分年度只有 3 个点」，用它判断「稳定性」统计效力太弱
        #   （3 个观测，且末年在窗口内不满一年）。滚动窗给出 ~(n-244)/20 个观测，
        #   可直接读「正收益窗口占比 / 最差窗口」，比 3 个年度点稳健得多。
        ROLL, STEP = 244, 20
        roll: list[dict] = []
        if n > ROLL:
            for a in range(0, n - ROLL + 1, STEP):
                b = a + ROLL
                v = _seg(a, b)
                if v is None:
                    continue
                roll.append({"start": str(dates[a]), "end": str(dates[b - 1]),
                             "ret": round(v, 2)})
        roll_pos = sum(1 for x in roll if x["ret"] > 0)
        roll_stats = {
            "window_days": ROLL, "step_days": STEP, "n_windows": len(roll),
            "pos_windows": roll_pos,
            "pos_ratio_pct": round(roll_pos / len(roll) * 100, 1) if roll else None,
            "median_ret": round(sorted(x["ret"] for x in roll)[len(roll) // 2], 2) if roll else None,
            "worst_ret": min((x["ret"] for x in roll), default=None),
            "best_ret": max((x["ret"] for x in roll), default=None),
            "windows": roll,
        }

        cands[tag] = {
            "label": m["label"], "pool": m["plan_per_theme"], "pos": m["max_pos"],
            "full_ret": m["total_return_pct"], "full_dd": m["max_drawdown_pct"],
            "full_win": m["trade_win_pct"], "n_trades": m["n_trades"],
            "is_ret": _seg(0, split), "oos_ret": _seg(split, n),
            "by_year": by_year,
            "rolling_12m": roll_stats,
            "oos_annualised": None,
        }
        seg_days = n - split
        if cands[tag]["oos_ret"] is not None and seg_days > 0:
            cands[tag]["oos_annualised"] = round(
                ((1 + cands[tag]["oos_ret"] / 100) ** (244 / seg_days) - 1) * 100, 2)

    out = {
        "mode": "main_path_walkforward",
        "schema": 2,
        "selection_rule": "IS收益降序、IS回撤升序、code升序；不用全期胜率/回撤",
        "min_win_is_only": args.min_win,
        "grid_file": str(args.grid),
        "grid_sha256": hashlib.sha256(Path(args.grid).read_bytes()).hexdigest(),
        "validator_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "params": {"is_frac": args.is_frac, "is_days": args.is_days,
                   "oos_days": args.oos_days, "step": args.step},
        "source_curves_recomputed": False,
        "n_combos": len(rows0), "n_days": n,
        "protocol_A_holdout": {
            "is": [dates[0], dates[split - 1]], "oos": [dates[split], dates[-1]],
            "champ": champ["code"], "champ_is_ret": round(champ["ret"], 2) if champ["ret"] is not None else None,
            "champ_oos_ret": round(oos_sorted[oos_rank]["ret"], 2) if oos_rank is not None else None,
            "champ_oos_pct": round(oos_pct, 1) if oos_pct is not None else None,
            "oos_median": round(oos_med, 2) if oos_med is not None else None,
            "spearman_is_oos": round(sp, 3),
        },
        "protocol_B_rolling": {
            "n_windows": len(windows), "unique_champs": uniq,
            "avg_oos_pct": round(avg_pct, 1) if avg_pct is not None else None,
            "windows": windows,
        },
        "candidate_compare": cands,
        "benchmark_index_pct": bench,
        "limitations": [
            "窗口边界换仓不连续（假定无成本换仓）；本策略均持 40~85 日，影响比短线更大",
            "窗口数少（≤6 个滚动窗），统计效力有限",
            "成分股前视偏差仍在，绝对收益及配置间相对排序都可能受影响",
            "切片沿用此前持仓，非从现金启动的独立OOS；首日以前无净值，以首日净值为基准",
            "本次只修正验证器，没有重算输入资金曲线；旧撮合/原始数据偏差仍保留在源曲线中",
            "本检验是对「择优过程」的检验，不推翻「无最优离场几何」这一既有结构结论",
        ],
    }
    out_path = Path(args.out) if args.out else (
        RESULT_DIR / "main_path_walkforward_v2.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    # ---------------- 控制台摘要 ----------------
    print("\n" + "=" * 80)
    print(f"主路径样本外验证  {len(rows0)} 组 × {n} 交易日")
    print("-" * 80)
    pa = out["protocol_A_holdout"]
    print(f"协议A 单次留出  IS {pa['is'][0]}~{pa['is'][1]}  OOS {pa['oos'][0]}~{pa['oos'][1]}")
    print(f"  IS 冠军：{pa['champ']}")
    print(f"    IS 收益 {pa['champ_is_ret']:+.2f}%  →  OOS 收益 {pa['champ_oos_ret']:+.2f}%"
          if pa["champ_oos_ret"] is not None else "    OOS 无数据")
    print(f"    OOS 分位 {pa['champ_oos_pct']}%（0=最好, 100=最差；无预测力期望≈50%）")
    print(f"    OOS 中位数 {pa['oos_median']:+.2f}%   Spearman(IS,OOS) = {pa['spearman_is_oos']}")
    pb = out["protocol_B_rolling"]
    print(f"协议B 滚动窗口  {pb['n_windows']} 窗，冠军去重 {pb['unique_champs']} 个"
          f"（去重数=窗数 ⇒ 每窗都换人，选择在拟合噪声）")
    print(f"    冠军 OOS 分位均值 {pb['avg_oos_pct']}%")
    print("-" * 80)
    print(f"{'候选':16s} {'池':>3s} {'仓':>4s} {'全期':>9s} {'胜率':>7s} {'回撤':>7s} "
          f"{'IS':>9s} {'OOS':>9s}")
    for tag, c in cands.items():
        print(f"{c['label']:16s} {c['pool']:>3d} {c['pos']:>4d} "
              f"{c['full_ret']:>+9.2f} {c['full_win']:>7.1f} {c['full_dd']:>7.2f} "
              f"{(c['is_ret'] if c['is_ret'] is not None else 0):>+9.2f} "
              f"{(c['oos_ret'] if c['oos_ret'] is not None else 0):>+9.2f}")
    print(f"{'买入持有上证':16s} {'':>3s} {'':>4s} {bench:>+9.2f}" if bench is not None else "")
    print("=" * 80)
    print(f"[wf] → {out_path}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
