#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""板块初期选股 + 买卖点方案 —— 一站式流水线。

回答浩哥的两个问题：
  Q1「板块行情初期适合买入的股票进行推荐」
      → 先用 stage.py 判定板块阶段，只在「启动期 / 发酵期」给出买入推荐
  Q2「根据量价等信息给出建议买入价和卖出价」
      → 用 levels.py 给出买入区间 / 止损 / 止盈 / 风险收益比

完整流程
--------
  1. 题材阶段判定（stage）        → 过滤掉不适合买入的阶段
  2. 题材内潜力龙头筛查（candidate）→ 得到候选股票池
  3. 逐只计算买卖点（levels）     → 得到可执行价位
  4. 综合排序 + 输出              → 报告 + JSON

★ 核心纪律（fail-closed）
  - 阶段不是「启动期/发酵期」→ 不给买入推荐，只提示观望
  - **可下单闸门 = 风险预算**（止损距离 <= 30% 且 止盈距离 >= 10%），
    不是盈亏比。旧的 rr >= 2.0 闸门已废弃 —— 挂单口径回测实测胜率随 rr
    **单调下降**（rr∈[1.0,1.5) 胜率 52.9%，rr≥3.0 仅 33.2%），旧闸门恰好拦掉了
    表现最好、占样本 73% 的那一档，导致线上长期输出 0 条推荐。
  - 所有价位都是「风险预算」而非预测，报告中必须声明

用法
----
  python -m engine.theme_pick --date 20260929 --themes 房地产,PCB,创新药

下游
----
  `scripts/build_playbook.py` 把本模块的输出变成可执行的交易计划书
  （环境档位 → 总仓位上限；固定分数风险法 → 每只买多少股）。
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config.settings import REPORT_DIR, resolve_trade_date  # noqa: E402
from quant.limit_up.stage import classify  # noqa: E402
from quant.screen.candidate import screen  # noqa: E402
from quant.screen.levels import plan  # noqa: E402
from quant.screen.intraday import build_plan as build_intraday_plan  # noqa: E402

# ★ 低吸候选器（实证：板块初期买"未涨停+放量"优于追涨停）
import importlib.util as _ilu  # noqa: E402

_ls = _ilu.spec_from_file_location(
    "low_absorb", str(ROOT / "scripts" / "low_absorb.py"))
_lm = _ilu.module_from_spec(_ls)
_ls.loader.exec_module(_lm)          # type: ignore[union-attr]
find_low_absorb = _lm.find_low_absorb


def _name_map(pro) -> dict[str, str]:
    try:
        nb = pro.stock_basic(exchange="", list_status="L", fields="ts_code,name")
        return {str(r["ts_code"]): str(r["name"]) for _, r in nb.iterrows()}
    except Exception:  # noqa: BLE001
        return {}


def _mk_item(c: dict, pl, th: str, st, route: str,
             intraday_day: str | None = None) -> dict:
    """把候选 + 买卖点方案合并成一条可执行的建议。

    intraday_day 不为空时，额外附上分时执行方案（日内时点与信号）。
    """
    item = {
        "theme": th, "theme_stage": st.stage_cn, "route": route,
        "ts_code": c["ts_code"], "name": pl.name,
        "candidate_score": c["score"],
        "candidate_reason": c["reason"],
        "last_close": pl.last_close,
        "buy_low": pl.buy_low, "buy_high": pl.buy_high,
        "stop_loss": pl.stop_loss,
        "take_profit_1": pl.take_profit_1,
        "take_profit_2": pl.take_profit_2,
        "rr_ratio": pl.rr_ratio,
        "feasible": pl.feasible,
        "entry_trigger": pl.entry_trigger,
        "exit_trigger": pl.exit_trigger,
        "verdict": pl.verdict,
        "atr_pct": pl.atr_pct,
        "is_limit_up": pl.metrics.get("is_limit_up", False),
        "metrics": pl.metrics,
        "notes": pl.notes,
    }
    # 分时执行方案（仅对可执行的标的花费额外调用）
    if intraday_day and pl.feasible:
        try:
            ip = build_intraday_plan(
                c["ts_code"], intraday_day, name=pl.name,
                buy_low=pl.buy_low, buy_high=pl.buy_high, day_stop=pl.stop_loss)
            item["intraday"] = {
                "date": intraday_day,
                "vwap": ip.vwap_day, "day_low": ip.day_low, "day_high": ip.day_high,
                "intraday_stop": ip.intraday_stop,
                "signals": ip.signals,
                "action_script": ip.action_script,
                "time_slots": ip.time_slots,
            }
        except Exception as e:  # noqa: BLE001
            item["intraday"] = {"error": f"分时方案失败: {e}"}
    return item


def run(date: str, themes: list[str], top_candidates: int = 3) -> dict:
    from datahub.rate_limit import get_pro
    pro = get_pro()
    nm = _name_map(pro)

    out: dict = {
        "date": date,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "themes": {},
        "buy_recommendations": [],
        "watch_only": [],
    }

    for th in themes:
        st = classify(th, date)
        blk: dict = {
            "stage": st.stage, "stage_cn": st.stage_cn,
            "buy_allowed": st.buy_allowed,
            "position_hint": st.position_hint,
            "confidence": st.confidence,
            "evidence": st.evidence,
            "metrics": st.metrics,
            "picks": [],
        }

        if st.buy_allowed:
            # ★ 两条选股路径，互为补充：
            #   路径A「低吸」= 买还没涨停的（实证更优，作为主推）
            #   路径B「龙头」= 板块内已有身位的强势股（作为备选）
            # ★ 取票口径（2026-09-30 变更）：find_low_absorb 内部已用确定性抽样
            #   取够 top_candidates 只，并**按 ts_code 升序**返回 —— 此处**不再切片**。
            #   原先写的是 top_n=top_candidates+2 再 [:top_candidates]，
            #   在多取 2 只后按代码序丢尾巴，等于按「沪/深」前缀做系统性剔除。
            la = find_low_absorb(th, date, top_n=top_candidates)
            la_cands = la.get("candidates", [])
            seen = set()
            for c in la_cands:
                code = c["ts_code"]
                seen.add(code)
                pl = plan(code, date, theme=th, name=c.get("name", code))
                blk["picks"].append(
                    _mk_item(c, pl, th, st, "低吸(未涨停放量)", intraday_day=date))
            # 备选：板块内强势股（含涨停身位）
            sc = screen(th, date, top_n=top_candidates)
            for c in sc.get("candidates", []):
                if c["ts_code"] in seen:
                    continue
                pl = plan(c["ts_code"], date, theme=th,
                          name=c.get("name") or nm.get(c["ts_code"], c["ts_code"]))
                blk["picks"].append(
                    _mk_item(c, pl, th, st, "强势股(含涨停身位)", intraday_day=date))

            for it in blk["picks"]:
                if it["feasible"]:
                    out["buy_recommendations"].append(it)
                else:
                    out["watch_only"].append(it)
        else:
            blk["note"] = (f"板块处于「{st.stage_cn}」，不属于适合买入的阶段，"
                           f"暂不推荐个股（建议等回踩/等阶段切换）")
            out["watch_only"].append({
                "theme": th, "theme_stage": st.stage_cn,
                "reason": blk["note"],
            })

        out["themes"][th] = blk

    # 排序：**止损距离升序**，同值按代码升序（确定性）。
    #
    # ★ 已移除 `candidate_score` 作为排序键（2026-09-30）。两个理由：
    #   ① 组合层回测证实「按打分取 Top」是**负增量**（3 源 × 3 个 N 全为负且
    #      随集中度单调恶化，见 reports/portfolio-20260930.html）；
    #   ② 两条路径的 score **量纲不同**（低吸 score 与强势股 score 是两套打分），
    #      混在一个 sort key 里比较本身就不成立。
    #   `candidate_score` 字段保留在结果中，仅作解释信息。
    #
    # ★ 同时移除 `rr_ratio` 作为排序键（2026-09-30 二次修正）。旧写法是
    #   `sort(key=lambda x: (-x["rr_ratio"], x["ts_code"]))`，与 `brief()` 里
    #   「不要用 rr_ratio」的声明**自相矛盾**，且 rr 是高波动股的副产物：
    #   止损越远 rr 越大，而止损远恰恰是风险更大的那些标的。
    #   现按止损距离升序 —— 这是**资金效率**的排序（止损近的同样 1% 账户风险
    #   能放下更大仓位），不是收益预测，不要读成"排名越前越会涨"。
    out["buy_recommendations"].sort(
        key=lambda x: (x["metrics"].get("risk_pct", 0.0), x["ts_code"]))

    # ★ 跨题材去重（2026-09-30 补）。
    #   同一只票可能同时出现在两个题材里（如 002074 同时在「电池」与「固态电池」），
    #   上面 `seen` 只在**单题材内**去重，所以扁平清单里会出现两条一模一样的建议。
    #   对逐题材查看无害，但 `buy_recommendations` 是**照着下单用的清单** ——
    #   重复条目会让人重复下单。此处按 ts_code 去重，并把归属题材合并展示。
    dedup: dict[str, dict] = {}
    for it in out["buy_recommendations"]:
        k = it["ts_code"]
        if k in dedup:
            ths = dedup[k]["theme"].split("/")
            if it["theme"] not in ths:
                dedup[k]["theme"] = "/".join(ths + [it["theme"]])
            continue
        dedup[k] = it
    out["buy_recommendations"] = sorted(
        dedup.values(), key=lambda x: (x["metrics"].get("risk_pct", 0.0), x["ts_code"]))
    return out


def brief(r: dict) -> str:
    lines = [f"\n{'='*66}",
             f"板块初期选股 + 买卖点方案   基准日 {r['date']}",
             f"{'='*66}"]
    for th, b in r["themes"].items():
        m = b["metrics"]
        lines.append(
            f"\n【{th}】{b['stage_cn']}  置信度{b['confidence']}  "
            f"涨停{m.get('limit_count',0)}家/最高{m.get('max_boards',0)}板/"
            f"量比{m.get('vol_ratio_5v20',0)}  ┃ 可买:{'是' if b['buy_allowed'] else '否'}")
        for e in b["evidence"]:
            lines.append(f"   · {e}")
        for p in b["picks"]:
            flag = "✔可执行" if p["feasible"] else "✗不建议"
            lines.append(
                f"   {flag} {p['name']}({p['ts_code']}) 现价{p['last_close']}  "
                f"买入 {p['buy_low']}~{p['buy_high']}  止损 {p['stop_loss']}  "
                f"止盈 {p['take_profit_1']}/{p['take_profit_2']}  "
                f"盈亏比 {p['rr_ratio']}")
        if b.get("note"):
            lines.append(f"   ⚠ {b['note']}")

    lines.append(f"\n{'—'*66}")
    lines.append("★ 清单顺序与推荐强度无关：低吸候选由确定性抽样取出，按代码升序排列；")
    lines.append("  candidate_score 只是「为什么出现在这里」的解释标签，不参与选择 ——")
    lines.append("  组合层回测已证实用它排序取 Top 是负增量（见 reports/portfolio-*.html）。")
    lines.append("  判断优先级请用 feasible（是否可下单）与 metrics 里的 risk_pct /")
    lines.append("  reward_pct（止损距离 / 止盈距离），**不要用 rr_ratio 或候选分** ——")
    lines.append("  挂单口径回测实测胜率随 rr 单调下降（rr∈[1.0,1.5) 胜率 52.9%，rr≥3.0 仅 33.2%），")
    lines.append("  旧的 rr≥2.0 闸门恰好拦掉了表现最好的那一档（占样本 73%）。")
    lines.append(f"可执行买入建议 {len(r['buy_recommendations'])} 条 / "
                 f"观望 {len(r['watch_only'])} 条")
    if not r["buy_recommendations"]:
        lines.append("★ 当前没有任何标的满足「题材阶段可买」+「风险预算可承受」——"
                     "这本身就是有效的风控结论。")
    return "\n".join(lines)


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    import argparse
    ap = argparse.ArgumentParser()
    # ★ 默认值不再是硬编码日期 —— 见 config.settings.resolve_trade_date 的说明。
    #   不传 --date 时会自动取「最近已完成交易日」，并在 stderr 打印来源。
    ap.add_argument("--date", default=None,
                    help="目标交易日 YYYYMMDD；不传则自动取最近已完成交易日")
    ap.add_argument("--themes", required=True)
    ap.add_argument("--top", type=int, default=3)
    args = ap.parse_args()

    date, src = resolve_trade_date(args.date)
    print(f"[theme_pick] 目标交易日 {date}（{src}）", file=sys.stderr)

    themes = [t.strip() for t in args.themes.split(",")]
    r = run(date, themes, top_candidates=args.top)
    txt = brief(r)
    print(txt, file=sys.stderr)

    p = REPORT_DIR / f"theme_pick_{date}.json"
    p.write_text(json.dumps(r, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(r, ensure_ascii=False, indent=2))
    print(f"\n[theme_pick] → {p}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
