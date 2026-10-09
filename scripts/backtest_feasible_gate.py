#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""研究：风险预算闸门（`feasible`）到底有没有意义 —— 正面对照实验。

★ 本脚本**不改变任何策略参数**（纪律 31 策略冻结期）：只读线上定稿口径
  （低吸路径 + `per_theme=1`，与 `build_playbook` 同源），把 `feasible` 当作
  **事后复算的标签**做对照；不改任何选股规则 / 几何（6.0/6.0/120）/ 仓位档 / 题材阈值。
  闸门常量 `MAX_RISK_PCT` / `MIN_REWARD_PCT` 一律**同源引用**，不硬编码、不调参。

为什么写这个
------------
线上 `build_playbook` 用 `feasible`（止损 ≤30% ∧ 止盈 ≥10%）过滤候选，
但**回测 `build_plans` 从不使用它**（`FINDINGS.md`「残余口径差异：本轮未消除」）。
于是「过了闸门的票是否真的更好」**从未被验证过** ——
`levels.py:300-307` 的注释只说明了**旧闸门**（`rr_ratio >= 2.0`）被回测证伪，
换成风险预算后**没有做同样的检验**。

本脚本做正面对照：把同一份 plan 拆成 **feasible / infeasible 互补两组**，
各跑一次组合模拟，比较单笔收益分布与离场原因构成。

设计要点
--------
1. **plan 用定稿口径**：低吸路径 + `per_theme=1`（与线上 `build_playbook` 同源）。
2. **闸门事后复算**：默认口径下 `entry_ref == entry_mid`（`levels.py:418`），
   故 risk/reward 可由 plan 已存的 `entry_mid/stop/tp` **精确还原**，
   常量**同源引用** `quant.screen.levels`，不硬编码 ⇒ 无需改动主回测脚本。
3. **两组互补**：B = feasible，C = infeasible，B ∪ C = A（全量）。
4. **主口径是「单笔」而非「组合总收益」**：`trade_median_pct` / `trade_win_pct`
   与仓位、资金利用率**无关**；组合层总收益会因「B 候选少 ⇒ 资金闲置」而系统性低估 B，
   故只看单笔，另跑一版宽松资金约束让**两组候选全部成交**，避免样本选择偏差。
5. 同时输出 `by_reason`，回答闸门的**设计意图**是否达成（它自称是「风险预算」，
   那就该看到止损触发比例下降，而不是收益变高）。

局限（必须与结论一起报）
------------------------
- 样本内结果，**不宣称统计显著**；不做样本外切分（本脚本只回答"有没有正向迹象"）。
- `already_held` 约束仍会让同一代码的重复挂单被拒，两组受影响方式一致，不偏袒任一方。
- 单笔收益是**成交笔**的分布，不等于「按信号下单都能成交」的可执行收益。
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import scripts.backtest_ab_tx as TX  # noqa: E402
import scripts.backtest_orderflow as OF  # noqa: E402
import scripts.backtest_plan_portfolio as BPP  # noqa: E402
import scripts.backtest_portfolio as PF  # noqa: E402
from config.settings import DATA_DIR, resolve_trade_date  # noqa: E402
from quant.screen.levels import MAX_RISK_PCT, MIN_REWARD_PCT  # noqa: E402

RESULT_DIR = DATA_DIR / "backtest"


def gate_detail(p: dict) -> tuple[bool, float, float]:
    """复算线上 `levels.plan()` 的 `feasible`，返回 (是否可下单, risk_pct, reward_pct)。

    与 `quant/screen/levels.py:517` 的判据逐条对应：
        feasible = (risk > 0) and risk_pct <= MAX_RISK_PCT and reward_pct >= MIN_REWARD_PCT
    默认口径下 `entry_ref == entry_mid`，故可直接由 plan 字段还原。
    """
    em = float(p.get("entry_mid") or 0.0)
    stop = float(p.get("stop") or 0.0)
    tp = float(p.get("tp") or 0.0)
    if em <= 0:
        return False, 0.0, 0.0
    risk_pct = (em - stop) / em * 100.0
    reward_pct = (tp - em) / em * 100.0
    ok = risk_pct <= MAX_RISK_PCT and reward_pct >= MIN_REWARD_PCT
    return ok, risk_pct, reward_pct


def load_state(start: str, end: str | None, min_limit: int, max_themes: int,
               plan_per_theme: int) -> dict:
    """装载回测所需的全部数据与 plan（与 `backtest_plan_portfolio.run()` 同源）。"""
    end, end_src = resolve_trade_date(end)
    pro = TX._pro()
    cal = pro.trade_cal(exchange="SSE", start_date=start, end_date=end)
    days = sorted(str(d) for d in cal[cal["is_open"] == 1]["cal_date"])
    mkt = TX.load_market(pro, days)
    lims = TX.load_limits(pro, days)
    days = [d for d in days if d in mkt]
    th_members = PF.load_themes_cached(pro, max_themes)
    regime = TX.market_regime(pro, days)
    hist = OF.build_hist_ohlc(mkt, days, set().union(*th_members.values()))
    plan = BPP.build_plans(days, mkt, lims, th_members, hist,
                           plan_per_theme, min_limit)
    return {"days": days, "mkt": mkt, "hist": hist, "plan": plan,
            "regime": regime, "end": end, "end_src": end_src}


def split_plan(plan: dict) -> tuple[dict, dict, dict, dict]:
    """把 plan 拆成 A(全量) / B(feasible) / C(infeasible)，并返回闸门统计。"""
    a, b, c = {}, {}, {}
    risks, rewards = [], []
    for k, items in plan.items():
        for it in items:
            ok, rk, rw = gate_detail(it)
            risks.append(rk)
            rewards.append(rw)
            a.setdefault(k, []).append(it)
            (b if ok else c).setdefault(k, []).append(it)
    stat = {
        "n_total": sum(len(v) for v in a.values()),
        "n_feasible": sum(len(v) for v in b.values()),
        "n_infeasible": sum(len(v) for v in c.values()),
        "risk_pct_median": round(statistics.median(risks), 2) if risks else 0.0,
        "reward_pct_median": round(statistics.median(rewards), 2) if rewards else 0.0,
        "n_risk_over": sum(1 for x in risks if x > MAX_RISK_PCT),
        "n_reward_under": sum(1 for x in rewards if x < MIN_REWARD_PCT),
    }
    return a, b, c, stat


def run_group(cfg: dict, st: dict, plan: dict, label: str) -> dict:
    r = BPP.simulate(cfg, st["days"], st["mkt"], st["hist"], plan, st["regime"])
    r["label"] = label
    return r


def _pct(x) -> str:
    return f"{x:+.2f}%" if isinstance(x, (int, float)) else "—"


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="20240101")
    ap.add_argument("--end", default=None, help="YYYYMMDD；不传取最近已完成交易日")
    ap.add_argument("--min-limit", type=int, default=3)
    ap.add_argument("--max-themes", type=int, default=40)
    ap.add_argument("--plan-per-theme", type=int, default=1,
                    help="造计划时每题材每天留几只（1 = 与线上 build_playbook 同源）")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    print(f"[gate] 装载数据 {args.start} ~ {args.end or '最近已完成交易日'} ...",
          file=sys.stderr)
    st = load_state(args.start, args.end, args.min_limit, args.max_themes,
                    args.plan_per_theme)
    a, b, c, stat = split_plan(st["plan"])
    print(f"[gate] plan 条目 {stat['n_total']}：过闸门 {stat['n_feasible']} / "
          f"未过 {stat['n_infeasible']}（窗口 {st['days'][0]}~{st['days'][-1]}）",
          file=sys.stderr)

    # ---- 两组配置 ----
    # ① 宽松：超大资金 + 超大并发 ⇒ **两组候选全部成交**，看纯粹的「票质量」差异
    loose = {"source": "B2", "per_theme": 9999, "max_pos": 99999,
             "allowed_regimes": ("up", "down", "range", "unknown"),
             "max_hold": BPP.MAX_HOLD, "init_cash": 1e9, "label": "宽松·全成交"}
    # ② 定稿：线上实际配置（仓 10，同题材最多持 1 只），看真实组合效果
    tight = {"source": "B2", "per_theme": 1, "max_pos": 10,
             "allowed_regimes": ("up", "down", "range", "unknown"),
             "max_hold": BPP.MAX_HOLD, "init_cash": BPP.INIT_CASH,
             "label": "定稿·仓10"}

    groups = [("A 全量", a), ("B 过闸门", b), ("C 未过闸门", c)]
    out = {"window": {"start": st["days"][0], "end": st["days"][-1],
                      "days": len(st["days"]), "end_src": st["end_src"],
                      "plan_per_theme": args.plan_per_theme,
                      "min_limit": args.min_limit},
           "gate": dict(stat, MAX_RISK_PCT=MAX_RISK_PCT,
                        MIN_REWARD_PCT=MIN_REWARD_PCT),
           "runs": {}}

    for cfg_name, cfg in (("loose", loose), ("tight", tight)):
        out["runs"][cfg_name] = {"label": cfg["label"], "groups": {}}
        print(f"\n{'='*104}\n【{cfg['label']}】\n{'='*104}")
        print(f"{'组':<12}{'笔数':>7}{'胜率':>9}{'单笔中位':>11}{'单笔均值':>11}"
              f"{'几何均值':>11}{'平均持有':>10}{'总收益':>11}{'回撤':>9}")
        for label, plan in groups:
            if not plan:
                print(f"{label:<12}{'（无候选）':>20}")
                continue
            r = run_group(cfg, st, plan, label)
            g = {k: r[k] for k in ("n_trades", "trade_win_pct", "trade_median_pct",
                                   "trade_mean_pct", "trade_geo_pct", "hold_mean_days",
                                   "total_return_pct", "max_drawdown_pct", "by_reason")}
            out["runs"][cfg_name]["groups"][label] = g
            print(f"{label:<12}{g['n_trades']:>7}{g['trade_win_pct']:>8.1f}%"
                  f"{g['trade_median_pct']:>10.2f}%{g['trade_mean_pct']:>10.2f}%"
                  f"{g['trade_geo_pct']:>10.2f}%{g['hold_mean_days']:>9.1f}"
                  f"{g['total_return_pct']:>10.2f}%{g['max_drawdown_pct']:>8.2f}%")
        # 离场原因构成（回答闸门的设计意图）
        print(f"\n  {'离场原因构成':<12}", end="")
        for label, _ in groups:
            gr = out["runs"][cfg_name]["groups"].get(label)
            if not gr:
                continue
            br = gr["by_reason"]
            tot = sum(br.values()) or 1
            parts = " ".join(f"{k}={v}({100*v/tot:.0f}%)" for k, v in sorted(br.items()))
            print(f"\n    {label:<12}{parts}", end="")
        print()

    # ---- 分年稳健性（回答「结论是不是只在某一年成立」）----
    # ★ `simulate` 不依赖 `hist`（只按 `plan.get(k)` 取），故可安全传 days 子集 +
    #   把 plan 的 key 整体平移（`k - lo`）；`mkt` / `regime` 都按日期索引，无需改。
    print(f"\n{'='*104}\n【分年稳健性（宽松·全成交，单笔中位 / 胜率 / 笔数）】")
    days_all = st["days"]
    year_rows = []
    for y in sorted({d[:4] for d in days_all}):
        lo = min(i for i, d in enumerate(days_all) if d[:4] == y)
        hi = max(i for i, d in enumerate(days_all) if d[:4] == y) + 1
        sub_days = days_all[lo:hi]
        line = f"  {y}  交易日 {len(sub_days):>3}"
        entry = {"year": y, "n_days": len(sub_days)}
        for gname, gplan in (("B 过闸门", b), ("C 未过闸门", c)):
            sub_plan = {k - lo: v for k, v in gplan.items() if lo <= k < hi}
            if not sub_plan:
                continue
            r = BPP.simulate(loose, sub_days, st["mkt"], st["hist"],
                             sub_plan, st["regime"])
            entry[gname] = {"n_trades": r["n_trades"],
                            "trade_median_pct": r["trade_median_pct"],
                            "trade_win_pct": r["trade_win_pct"]}
            line += (f"   | {gname}: 中位{r['trade_median_pct']:+7.2f}% "
                     f"胜率{r['trade_win_pct']:5.1f}% n={r['n_trades']:>4}")
        print(line)
        year_rows.append(entry)
    out["by_year_loose"] = year_rows

    # ---- 结论摘要（只给方向，不做显著性宣称）----
    lg = out["runs"]["loose"]["groups"]
    verdict = {}
    if "B 过闸门" in lg and "C 未过闸门" in lg:
        bb, cc = lg["B 过闸门"], lg["C 未过闸门"]
        verdict = {
            "median_diff_pp": round(bb["trade_median_pct"] - cc["trade_median_pct"], 3),
            "win_diff_pp": round(bb["trade_win_pct"] - cc["trade_win_pct"], 2),
            "mean_diff_pp": round(bb["trade_mean_pct"] - cc["trade_mean_pct"], 3),
            "stop_share_B": round(100 * bb["by_reason"].get("stop", 0)
                                  / (sum(bb["by_reason"].values()) or 1), 1),
            "stop_share_C": round(100 * cc["by_reason"].get("stop", 0)
                                  / (sum(cc["by_reason"].values()) or 1), 1),
        }
    out["verdict_inputs"] = verdict

    print(f"\n{'='*104}\n【单笔维度差异（宽松口径，正 = 过闸门更好）】")
    if verdict:
        print(f"  单笔中位收益差 {verdict['median_diff_pp']:+.2f}pp；"
              f"胜率差 {verdict['win_diff_pp']:+.2f}pp；"
              f"单笔均值差 {verdict['mean_diff_pp']:+.2f}pp")
        print(f"  止损触发占比：过闸门 {verdict['stop_share_B']:.1f}% vs "
              f"未过闸门 {verdict['stop_share_C']:.1f}%")
    print("  ⚠️ 样本内结果，不宣称统计显著；结论须连着口径一起报。")

    p = Path(args.out) if args.out else (RESULT_DIR / "feasible_gate_study.json")
    p.parent.mkdir(parents=True, exist_ok=True)
    payload = dict(out, generated_at=datetime.now().isoformat(timespec="seconds"))
    p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n[gate] → {p}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
