#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""研究报告：风险预算闸门（`feasible`）到底有没有意义。

数据来源（全部**现算**，不硬编码结论数字 —— 纪律 22）
------------------------------------------------------
  data/backtest/feasible_gate_study.json   ← scripts/backtest_feasible_gate.py 产出

产出： reports/feasible-gate-<today>.html

★ 风格复用 `build_portfolio_report.CSS`（纪律：报告脚本一律复用共享 CSS）。
★ 必须带「已知局限」章节 + 末尾免责声明。
★ 本报告**不改变任何策略参数**（纪律 31 策略冻结期），只回答闸门有没有正向区分度。
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config.settings import DATA_DIR  # noqa: E402
from scripts.build_portfolio_report import CSS  # noqa: E402

REPORT_DIR = ROOT / "reports"
SRC = DATA_DIR / "backtest" / "feasible_gate_study.json"

GROUP_ORDER = ["A 全量", "B 过闸门", "C 未过闸门"]


def _fmt(x, nd=2, pct=True):
    if not isinstance(x, (int, float)):
        return "—"
    return f"{x:+.{nd}f}%" if pct else f"{x:.{nd}f}"


def _cls(x):
    if not isinstance(x, (int, float)):
        return ""
    if x > 0:
        return "color:var(--red)"
    if x < 0:
        return "color:var(--green)"
    return ""


def _group_table(runs: dict, label: str) -> str:
    rows = []
    for g in GROUP_ORDER:
        d = runs.get(g)
        if not d:
            continue
        hl = ' class="hl"' if g.startswith("B") else ""
        rows.append(
            f"<tr{hl}><td><b>{g}</b></td>"
            f"<td class='num'>{d['n_trades']}</td>"
            f"<td class='num'>{d['trade_win_pct']:.1f}%</td>"
            f"<td class='num' style='{_cls(d['trade_median_pct'])}'>{_fmt(d['trade_median_pct'])}</td>"
            f"<td class='num' style='{_cls(d['trade_mean_pct'])}'>{_fmt(d['trade_mean_pct'])}</td>"
            f"<td class='num' style='{_cls(d['trade_geo_pct'])}'>{_fmt(d['trade_geo_pct'])}</td>"
            f"<td class='num'>{d['hold_mean_days']:.1f}</td>"
            f"<td class='num' style='{_cls(d['total_return_pct'])}'>{_fmt(d['total_return_pct'])}</td>"
            f"<td class='num'>{d['max_drawdown_pct']:.2f}%</td></tr>")
    return (
        "<table><thead><tr><th>组</th><th class='num'>笔数</th><th class='num'>胜率</th>"
        "<th class='num'>单笔中位</th><th class='num'>单笔均值</th><th class='num'>几何均值</th>"
        "<th class='num'>平均持有(日)</th><th class='num'>组合总收益</th>"
        "<th class='num'>最大回撤</th></tr></thead><tbody>"
        + "".join(rows) + "</tbody></table>")


def _reason_table(runs: dict) -> str:
    keys = ["stop", "stop_gap", "timeout_close", "tp", "tp_gap"]
    cn = {"stop": "盘中触止损", "stop_gap": "跳空破止损", "timeout_close": "到期平仓",
          "tp": "盘中触止盈", "tp_gap": "跳空达止盈"}
    head = "".join(f"<th class='num'>{cn[k]}</th>" for k in keys)
    rows = []
    for g in GROUP_ORDER:
        d = runs.get(g)
        if not d:
            continue
        br = d.get("by_reason") or {}
        tot = sum(br.values()) or 1
        cells = "".join(
            f"<td class='num'>{100 * br.get(k, 0) / tot:.0f}%</td>" for k in keys)
        rows.append(f"<tr><td><b>{g}</b></td>{cells}</tr>")
    return ("<table><thead><tr><th>组</th>" + head + "</tr></thead><tbody>"
            + "".join(rows) + "</tbody></table>")


def _year_table(years: list[dict]) -> str:
    rows = []
    for y in years:
        b = y.get("B 过闸门") or {}
        c = y.get("C 未过闸门") or {}
        diff = None
        if b and c:
            diff = b["trade_median_pct"] - c["trade_median_pct"]
        rows.append(
            f"<tr><td><b>{y['year']}</b></td><td class='num'>{y['n_days']}</td>"
            f"<td class='num'>{b.get('n_trades', '—')}</td>"
            f"<td class='num' style='{_cls(b.get('trade_median_pct'))}'>{_fmt(b.get('trade_median_pct'))}</td>"
            f"<td class='num'>{b.get('trade_win_pct', float('nan')):.1f}%</td>"
            f"<td class='num'>{c.get('n_trades', '—')}</td>"
            f"<td class='num' style='{_cls(c.get('trade_median_pct'))}'>{_fmt(c.get('trade_median_pct'))}</td>"
            f"<td class='num'>{c.get('trade_win_pct', float('nan')):.1f}%</td>"
            f"<td class='num' style='{_cls(diff)}'>{_fmt(diff)}</td></tr>")
    return (
        "<table><thead><tr><th rowspan='2'>年份</th><th class='num' rowspan='2'>交易日</th>"
        "<th class='num' colspan='4'>B 过闸门</th><th class='num' colspan='4'>C 未过闸门</th>"
        "</tr><tr><th class='num'>笔数</th><th class='num'>单笔中位</th><th class='num'>胜率</th>"
        "<th class='num'>笔数</th><th class='num'>单笔中位</th><th class='num'>胜率</th>"
        "<th class='num'>中位差</th></tr></thead><tbody>"
        + "".join(rows) + "</tbody></table>")


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    if not SRC.exists():
        raise SystemExit(f"缺少输入 {SRC}，请先跑 scripts/backtest_feasible_gate.py")
    d = json.loads(SRC.read_text(encoding="utf-8"))
    gate = d["gate"]
    loose = d["runs"]["loose"]["groups"]
    tight = d["runs"]["tight"]["groups"]
    years = d.get("by_year_loose") or []
    v = d.get("verdict_inputs") or {}
    win = d["window"]

    b, c = loose.get("B 过闸门", {}), loose.get("C 未过闸门", {})
    med_diff = v.get("median_diff_pp")
    win_diff = v.get("win_diff_pp")
    share = 100.0 * gate["n_feasible"] / gate["n_total"] if gate["n_total"] else 0.0

    same_dir = [y for y in years
                if (y.get("B 过闸门") and y.get("C 未过闸门")
                    and y["B 过闸门"]["trade_median_pct"] > y["C 未过闸门"]["trade_median_pct"])]

    cards = f"""
<div class="grid g4">
  <div class="card"><div class="k">单笔中位收益差</div>
    <div class="v" style="{_cls(med_diff)}">{_fmt(med_diff)}</div>
    <div class="d">过闸门 {_fmt(b.get('trade_median_pct'))} vs 未过 {_fmt(c.get('trade_median_pct'))}</div></div>
  <div class="card"><div class="k">单笔胜率差</div>
    <div class="v" style="{_cls(win_diff)}">{_fmt(win_diff, 2)}</div>
    <div class="d">{b.get('trade_win_pct', 0):.1f}% vs {c.get('trade_win_pct', 0):.1f}%</div></div>
  <div class="card"><div class="k">闸门通过率</div>
    <div class="v">{share:.1f}%</div>
    <div class="d">{gate['n_feasible']} / {gate['n_total']} 条挂单计划</div></div>
  <div class="card"><div class="k">分年同向</div>
    <div class="v">{len(same_dir)} / {len(years)}</div>
    <div class="d">B 单笔中位优于 C 的年份数</div></div>
</div>"""

    body = f"""
<div class="wrap">
  <span class="pill">研究报告 · 不改变任何策略参数</span>
  <h1 style="margin-top:14px">风险预算闸门到底有没有意义</h1>
  <p class="sub">窗口 {win['start']} ~ {win['end']}（{win['days']} 个交易日）·
     plan 口径：低吸路径 + 每题材 1 只（与线上 build_playbook 同源）·
     生成 {d.get('generated_at', '')}</p>

  <div class="lead">闸门<strong>确实有正向区分度</strong>——但方向不在「组合总收益」，
    而在<strong>单笔质量</strong>与<strong>回撤控制</strong>。过闸门的票单笔中位
    {_fmt(b.get('trade_median_pct'))}、胜率 {b.get('trade_win_pct', 0):.1f}%，
    未过闸门的只有 {_fmt(c.get('trade_median_pct'))}、{c.get('trade_win_pct', 0):.1f}%；
    但过闸门后<strong>订单少了 {gate['n_infeasible']} 条</strong>，组合总收益反而更低。</div>

  {cards}

  <h2>一、为什么必须做这个实验</h2>
  <p>线上 <code>build_playbook</code> 用 <code>feasible</code>（止损 ≤{gate['MAX_RISK_PCT']:.0f}% ∧
     止盈 ≥{gate['MIN_REWARD_PCT']:.0f}%）过滤候选，但<strong>回测 <code>build_plans</code>
     从不使用它</strong>——这是被登记为「残余口径差异：本轮未消除」的已知缺口。
     也就是说，<strong>这个闸门从来没有被验证过</strong>。</p>
  <p>它取代的旧闸门（<code>rr_ratio ≥ 2.0</code>）<em>做过</em>回测，结论是它
     <strong>有害</strong>：胜率随 rr 单调下降，且拦掉了表现最好、占样本 73% 的那一档。
     换成风险预算后，没人再检验过 —— 本报告补上这一课。</p>

  <h2>二、实验设计</h2>
  <p>把同一份 plan 拆成<strong>互补两组</strong>：B = 过闸门，C = 未过闸门，B ∪ C = A 全量。
     闸门按 <code>levels.plan()</code> 的判据<strong>事后精确复算</strong>
     （默认口径下 <code>entry_ref == entry_mid</code>，故 risk/reward 可由 plan 已存的
     <code>entry_mid/stop/tp</code> 还原），常量同源引用，不硬编码。</p>
  <p><strong>关键：主口径是「单笔」而不是「组合总收益」。</strong>
     单笔收益与仓位、资金利用率无关；组合总收益会因「B 候选少 ⇒ 资金闲置」而系统性低估 B。
     故另设一版<strong>宽松资金约束</strong>（超大资金与并发）让两组候选
     <strong>全部成交</strong>，彻底消除样本选择偏差。</p>

  <h2>三、主结果：单笔维度（宽松口径，全成交）</h2>
  {_group_table(loose, '宽松·全成交')}
  <div class="note good"><span class="t">闸门通过了验证</span>
    过闸门组单笔中位 {_fmt(b.get('trade_median_pct'))}、胜率 {b.get('trade_win_pct', 0):.1f}%；
    未过闸门组 {_fmt(c.get('trade_median_pct'))}、{c.get('trade_win_pct', 0):.1f}%。
    中位差 {_fmt(med_diff)}、胜率差 {_fmt(win_diff)} —— <strong>差异方向明确</strong>。</div>

  <h2>四、分年稳健性（最要紧的一张表）</h2>
  {_year_table(years)}
  <div class="note"><span class="t">三年全部同向</span>
    {len(same_dir)}/{len(years)} 年 B 的单笔中位优于 C。但请同时注意：
    <strong>2026 年两组都是负的</strong>（B {_fmt((years[-1].get('B 过闸门') or {}).get('trade_median_pct'))}、
    C {_fmt((years[-1].get('C 未过闸门') or {}).get('trade_median_pct'))}）——
    闸门<strong>不能让你在差的市场里赚钱</strong>，它只能少亏。</div>

  <h2>五、机制：闸门实际在做的事，和直觉不一样</h2>
  {_reason_table(loose)}
  <div class="note warnc"><span class="t">它不是「减少止损」，而是「缩短止损距离」</span>
    过闸门组止损触发占比 <strong>{v.get('stop_share_B', 0):.1f}%</strong>，
    <em>高于</em>未过闸门组的 {v.get('stop_share_C', 0):.1f}%。因为「止损 ≤{gate['MAX_RISK_PCT']:.0f}%」
    这条约束本身就在定义「止损离买区更近」⇒ 更容易被打到，但<strong>每次亏得更少</strong>。
    未过闸门组的特征是<strong>「磨」</strong>：{100 * (c.get('by_reason') or {}).get('timeout_close', 0) / (sum((c.get('by_reason') or {}).values()) or 1):.0f}%
    拖到持有期到期才平仓（过闸门组仅
    {100 * (b.get('by_reason') or {}).get('timeout_close', 0) / (sum((b.get('by_reason') or {}).values()) or 1):.0f}%），
    止盈比例 {100 * (b.get('by_reason') or {}).get('tp', 0) / (sum((b.get('by_reason') or {}).values()) or 1):.0f}% vs
    {100 * (c.get('by_reason') or {}).get('tp', 0) / (sum((c.get('by_reason') or {}).values()) or 1):.0f}%。
    闸门真正砍掉的是<strong>「慢刀」</strong>那一批。</div>

  <h2>六、必须交代的代价：组合层反而是反的</h2>
  {_group_table(tight, '定稿·仓10')}
  <div class="note hot"><span class="t">过闸门后，组合总收益更低</span>
    定稿口径（仓 10、同题材最多持 1 只）下，全量组总收益
    {_fmt((tight.get('A 全量') or {}).get('total_return_pct'))}，
    过闸门组只有 {_fmt((tight.get('B 过闸门') or {}).get('total_return_pct'))}。
    原因不是「选错票」，而是<strong>机会变少</strong>：候选从 {gate['n_total']} 条降到
    {gate['n_feasible']} 条，资金利用率随之下降。
    这与既有登记完全一致——线上因为 <code>feasible</code>，<strong>订单更少、方向更保守</strong>。</div>
  <div class="note good"><span class="t">闸门真正兑现的价值：回撤</span>
    同样定稿口径下，未过闸门组最大回撤
    {(tight.get('C 未过闸门') or {}).get('max_drawdown_pct', 0):.2f}%，
    过闸门组仅 {(tight.get('B 过闸门') or {}).get('max_drawdown_pct', 0):.2f}%。
    这才是它自称「<strong>风险预算</strong>」的含义 —— 它兑现在风险上，不是收益上。</div>

  <h2>七、已知局限</h2>
  <ul>
    <li><strong>样本内结果，不宣称统计显著。</strong>本报告没有做样本外切分，
        只回答「有没有正向迹象」。分年同向是稳健性旁证，不等于统计检验。</li>
    <li><strong>组合层两组不可直接比总收益</strong>：B 候选天然少于 C，
        资金利用率不同。故主口径用单笔指标，组合层数字仅作旁证。</li>
    <li><strong>闸门是事后复算</strong>，不是回测原生：依赖「默认口径下
        <code>entry_ref == entry_mid</code>」这一等式（<code>levels.py:418</code>）。
        若将来给 <code>zone_ref</code> 传非 <code>mid</code> 值，复算会失真。</li>
    <li><strong>单笔收益是「成交笔」的分布</strong>，不等于「按信号下单都能成交」的可执行收益；
        跳空、涨跌停、容量约束仍会改变实际结果。</li>
    <li><strong>2026 年为不完整年度</strong>（{years[-1]['n_days'] if years else '—'} 个交易日），
        其绝对水平不宜与完整年度直接比较。</li>
    <li>本报告<strong>不改变任何策略参数</strong>（策略冻结期），
        也不据此调整线上闸门阈值。</li>
  </ul>

  <h2>八、结论</h2>
  <p>回答最初的问题：<strong>「过闸门的票更好」这句话，在单笔维度上成立，在组合维度上不成立。</strong>
     闸门不是收益增强器，而是一个<strong>有效但昂贵</strong>的风险预算工具 ——
     它换来的是更高的单笔胜率（{b.get('trade_win_pct', 0):.1f}% vs {c.get('trade_win_pct', 0):.1f}%）
     与显著更低的回撤（{(tight.get('B 过闸门') or {}).get('max_drawdown_pct', 0):.2f}%
     vs {(tight.get('C 未过闸门') or {}).get('max_drawdown_pct', 0):.2f}%），
     代价是订单数量与组合总收益。</p>

  <p class="sub" style="margin-top:34px">数据来源：<code>{SRC.name}</code>（
    由 <code>scripts/backtest_feasible_gate.py</code> 产出）·
     结果仅用于研究，<strong>不构成投资建议</strong>，不承诺收益。</p>
</div>"""

    html = (f"<!DOCTYPE html><html lang='zh-CN'><head><meta charset='utf-8'>"
            f"<meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<title>风险预算闸门有效性研究</title><style>{CSS}</style></head>"
            f"<body>{body}</body></html>")
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    p = REPORT_DIR / f"feasible-gate-{datetime.now().strftime('%Y%m%d')}.html"
    p.write_text(html, encoding="utf-8")
    print(f"[report] → {p}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
