# -*- coding: utf-8 -*-
"""飞书「策略说明」通用口径行（唯一来源，参数直接取 config/v7.py）。

由 scripts/feishu_v7_record.py 消费；与 engine/v7_layers.py 的「各层买卖点」表拼接后写入飞书。
这里仅生成行。feishu_v7_record.py 会同时写入远程策略说明和每日信号。
"""
from __future__ import annotations
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from config import v7 as V  # noqa: E402


def _bench_by_year(root, end, start=None):
    """上证价格指数年度涨跌（%），最后一年截至 end。"""
    import pickle
    p = root / "data" / "index" / "sse_daily.pkl"
    try:
        sse = pickle.loads(p.read_bytes())
    except Exception:
        return {}
    days = sorted(d for d, row in sse.items() if isinstance(row, dict) and row.get("close")
                  and (not start or d >= start) and d <= end)
    if not days or days[-1] != end or (start and days[0] != start):
        return {}
    # 与收益表一致，第一段以回放首日收盘为基准，后续年度承接前一交易日收盘。
    anchor = float(sse[days[0]]["close"])
    out = {}
    for i, day in enumerate(days):
        if i + 1 < len(days) and days[i + 1][:4] == day[:4]:
            continue
        close = float(sse[day]["close"])
        if anchor > 0:
            out[day[:4]] = (close / anchor - 1) * 100
        anchor = close
    return out


def _win_by_year(base):
    """已平仓按退出年份的扣费胜率（%）。"""
    cost = float(base.get("cost_all_in_pct_exact") or base.get("cost_all_in_pct") or 0.0) / 100.0
    hits, cnt = {}, {}
    for t in base.get("trades") or []:
        y = str(t.get("x") or t.get("exit") or "")[:4]
        if not y:
            continue
        net = (1 + float(t.get("ret") or 0.0) / 100.0) * (1 - cost) - 1
        hits[y] = hits.get(y, 0) + (1 if net > 0 else 0)
        cnt[y] = cnt.get(y, 0) + 1
    return {y: hits[y] / cnt[y] * 100 for y in hits}


def _n_year(base, y):
    return sum(1 for t in (base.get("trades") or []) if str(t.get("x") or t.get("exit") or "")[:4] == y)


def rows() -> list[list[str]]:
    gap = getattr(V, "ABORT_OPEN_GAP_PCT", 9.5)
    r = [["项目", "口径", "备注"]]
    effective = V.RULE_EFFECTIVE_DATE
    r.append(["版本/口径", f"{V.RULE_PROFILE}，自 {effective[:4]}-{effective[4:6]}-{effective[6:]} 收盘信号起采用",
              "主板非 ST 放量突破、单仓、T+1。已发出的开盘计划按原归档执行。"])
    # 完整逐层规则由 feishu_v7_record.strategy_rows 追加，与 Markdown 和面板共用。
    r.append(["买点市场门（大盘层）", f"涨停家数 ≥ {V.MIN_LIMIT_UP} 且信号日情绪分 ≥ {V.SENT_BUY_MIN}，缺值不开仓。",
              "行业、概念、个股和执行条件见下方各层规则。候选通过持仓、对账及风控检查后才可能成为新增计划。"])
    r.append(["卖点", "五条个股规则和一条板块趋势规则。大盘跌破 MA7 只披露。",
              f"上证收盘 ≥ MA7 且前一日情绪分 > {V.SENT_HOLD_MAX} 才暂缓普通卖点，待卖继续保留。"])
    base_path = ROOT / "reports/v7_base_latest.json"
    nav_path = ROOT / "reports/v7_nav.json"
    if base_path.exists() and nav_path.exists():
        base = json.loads(base_path.read_text(encoding="utf8"))
        nav = json.loads(nav_path.read_text(encoding="utf8"))
        if "net_cum_pct" in nav and nav["end"] == base.get("meta", {}).get("end"):
            r.append(["冻结研究（含事后成分）", f"{nav['start']}～{nav['end']}，已平仓 {len(base['trades'])} 笔，"
                      f"期末持仓 {len(base.get('open_positions', []))} 笔",
                      f"逐日盯市扣费累计 {nav['net_cum_pct']:+.2f}%，扣费净值最大回撤 {nav['mdd_net_nav_pct']:.2f}%"])
            _bench = _bench_by_year(ROOT, nav["end"], nav["start"])
            _win = _win_by_year(base)

            def _year_cell(y):  # noqa: ANN001
                parts = [f"{y} {nav['net_by_year_pct'][y]:+.2f}%"]
                if y in _bench:
                    parts.append(f"上证 {_bench[y]:+.2f}%")
                    parts.append(f"超额 {nav['net_by_year_pct'][y] - _bench[y]:+.2f}pp")
                if y in _win:
                    parts.append(f"净胜率 {_win[y]:.1f}%({_n_year(base, y)}笔)")
                return "，".join(parts)

            r.append(["分年（扣费盯市 vs 上证）", "；".join(_year_cell(y) for y in nav["net_by_year_pct"]),
                      f"含持仓浮盈亏；超额=策略净−上证价格指数涨跌（不含分红）；最后一年截至 {nav['end']}。"])
            r.append(["已平仓", f"已平仓净累计 {base['net_cum']:+.2f}%，扣费盈利比例 {nav['closed_net_win_pct']:.2f}%",
                      "已平仓交易计入胜率，期末未平仓另按收盘估值。"])
            drop = nav["closed_net_drop_best_pct"].get("10")
            if drop is not None:
                r.append(["盈利集中度", f"剔除最赚钱的十笔后，已平仓交易扣费复利 {drop:+.2f}%",
                          "保留原有其他成交，衡量样本对右尾收益的依赖。"])
    r.append(["参数选择", f"{V.RULE_PROFILE} 由全期筛选，2026 年参与选参。冻结研究使用事后成分及开盘全额成交假设。",
              "另按当时可知成分回放，133 笔累计净收益 +33.46%，扣费日净最大回撤 67.77%。两者均未叠加账户停机。"])
    r.append(["历史成分核验（PIT）", "信号日行业、已观测 ETF 代理与概念。缺口处理见 docs/PIT_ARCHIVE_SOP.md。",
              "按时点取成分的回放见 research/rebuild/p01_pit_audit.py。"])
    r.append(["前向对照账户", f"两组虚拟账户分别为 {V.RULE_PROFILE} 和附加个股 MA7>MA28>MA56 的过滤组。",
              "train_net 为影子账户的稳定键。非历史主流程推进观察账户，外部任务单独同步表格。"])
    r.append(["定时任务", "P01 工作日 09:00 重推已存计划，20:00 主选股。",
              "按交易日历确定下一交易日，周末或节假日不改变已归档计划。实际运行状态查调度平台。"])
    r.append(["执行", f"开盘涨幅 ≥ {gap:g}% 放弃本次买入，除权日按官方参考价重算。已有持仓按计划退出。",
              "同开盘换仓前须确认原仓已卖清、资金已可用。"])
    r.append(["数据", "前复权日线用于计算指标，分钟线用于尾盘过滤。尾段缺失会剔除相应候选。",
              "分钟和辅助数据刷新、飞书表格同步、回测净值生成由外部流程另行编排。"])
    r.append(["文档", "AGENTS.md、docs/STATUS.md、docs/V7_STRATEGY.md、docs/V7_PLAYBOOK.md",
              "v7_base_latest 和 v7_nav 属于回测。真实成交查 v7_fills.jsonl 与券商回报。"])
    r.append(["声明", "仅为量化研究参考，不构成投资建议", "研究收益和纸面信号不能当作实际成交或未来表现。"])
    return r


if __name__ == "__main__":
    for row in rows():
        print(" | ".join(str(x) for x in row))
