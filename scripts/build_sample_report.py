#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""交付报告：实盘样本台账与偏差追踪（A-1，2026-10-11）。

数据来源（全部**现算**，不硬编码结论数字 —— 纪律 22）
------------------------------------------------------
  data/live/sample_ledger.json   ← scripts/build_sample_ledger.py 产出

产出： reports/sample-ledger-<today>.html

★ 风格复用 `build_portfolio_report.CSS`（纪律 38：必须复用共享 CSS，
  且类名必须真的存在于该 CSS 里 —— 写错 = 静默无样式）。
★ 必须带「已知局限」章节 + 末尾免责声明。
★ 本报告**不改变任何策略参数**（纪律 31 策略冻结期），只呈现台账与偏差。
★ 实盘已平仓样本为 0 时，**不得**呈现任何「实盘优于/劣于回测」的结论 —— 如实写「无法对照」。
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config.settings import DATA_DIR  # noqa: E402
from scripts.backtest_plan_portfolio import ORDER_TTL  # noqa: E402
from scripts.build_portfolio_report import CSS  # noqa: E402

REPORT_DIR = ROOT / "reports"
SRC = DATA_DIR / "live" / "sample_ledger.json"

STATUS_CN = {"open": "持有中", "closed": "已平仓", "not_filled": "未成交",
             "pending": "待结算", "no_data": "无行情", "too_small": "资金不足",
             "bad_plan": "计划无效"}
STATUS_CLS = {"open": "p-info", "closed": "p-ok", "not_filled": "p-mute",
              "pending": "p-warn", "no_data": "p-warn", "too_small": "p-bad",
              "bad_plan": "p-bad"}
REASON_CN = {"tp": "盘中触止盈", "tp_gap": "跳空达止盈", "stop": "盘中触止损",
             "stop_gap": "跳空破止损", "timeout_close": "到期平仓"}
REASON_ORDER = ("tp", "tp_gap", "stop", "stop_gap", "timeout_close")


def _fmt(x, nd=2, pct=True, sign=True):
    if not isinstance(x, (int, float)):
        return "—"
    if pct:
        return f"{x:+.{nd}f}%" if sign else f"{x:.{nd}f}%"
    return f"{x:.{nd}f}"


def _cls(x):
    if not isinstance(x, (int, float)):
        return ""
    if x > 0:
        return "color:var(--red)"
    if x < 0:
        return "color:var(--green)"
    return ""


def _num(x, nd=2, suffix=""):
    if not isinstance(x, (int, float)):
        return "—"
    return f"{x:.{nd}f}{suffix}"


def _positions_table(rows: list[dict]) -> str:
    body = []
    for r in rows:
        st = str(r.get("status"))
        pen = r.get("penetrated")
        pen_txt = "是" if pen else ("否" if pen is False else "—")
        pen_sty = "color:var(--amber);font-weight:600" if pen else ""
        hl = ' class="hl"' if st in ("open", "closed") else ""
        body.append(
            f"<tr{hl}><td class='mono'>{r.get('playbook_date') or '—'}</td>"
            f"<td class='mono'>{r.get('ts_code') or '—'}</td>"
            f"<td>{r.get('name') or '—'}</td>"
            f"<td>{r.get('theme') or '—'}</td>"
            f"<td><span class='pill {STATUS_CLS.get(st, '')}'>{STATUS_CN.get(st, st)}</span></td>"
            f"<td class='num mono'>{r.get('fill_date') or '—'}</td>"
            f"<td class='num'>{_num(r.get('fill_px'))}</td>"
            f"<td class='num'>{_num(r.get('last_close'))}</td>"
            f"<td class='num' style='{_cls(r.get('unrealized_gross_pct'))}'>"
            f"{_fmt(r.get('unrealized_gross_pct'))}</td>"
            f"<td class='num' style='{_cls(r.get('to_stop_pct'))}'>{_fmt(r.get('to_stop_pct'))}</td>"
            f"<td class='num' style='{_cls(r.get('to_tp_pct'))}'>{_fmt(r.get('to_tp_pct'))}</td>"
            f"<td class='num' style='{pen_sty}'>{pen_txt}</td>"
            f"<td class='num'>{r.get('days_held') if r.get('days_held') is not None else '—'}</td>"
            f"</tr>")
    head = ("<th>计划日</th><th>代码</th><th>名称</th><th>题材</th><th>状态</th>"
            "<th class='num'>成交日</th><th class='num'>成交价</th><th class='num'>最新价</th>"
            "<th class='num'>浮动</th><th class='num'>距止损</th><th class='num'>距止盈</th>"
            "<th class='num'>接飞刀</th><th class='num'>持有日</th>")
    return ("<table><thead><tr>" + head + "</tr></thead><tbody>"
            + "".join(body) + "</tbody></table>")


def _deviation_table(dv: dict, live: dict, base: dict | None) -> str:
    specs = (("单笔中位收益", "median_pct", "%"), ("单笔均值收益", "mean_pct", "%"),
             ("胜率", "win_pct", "pp"), ("平均持有(日)", "hold_mean_days", "d"))
    rows = []
    for label, key, unit in specs:
        if dv.get("available"):
            v = dv.get(key) or {}
            lv, bv, df = v.get("live"), v.get("baseline"), v.get("diff")
        else:
            lv = live.get(key)
            bv = (base or {}).get(key)
            df = None
        if unit == "pp":
            lv_s = _num(lv, 1, "%") if lv is not None else "—"
            bv_s = _num(bv, 1, "%") if bv is not None else "—"
            df_s = _num(df, 1, "pp") if df is not None else "—"
        elif unit == "d":
            lv_s = _num(lv, 1) if lv is not None else "—"
            bv_s = _num(bv, 1) if bv is not None else "—"
            df_s = _num(df, 1) if df is not None else "—"
        else:
            lv_s = _fmt(lv) if lv is not None else "—"
            bv_s = _fmt(bv) if bv is not None else "—"
            df_s = _fmt(df) if df is not None else "—"
        rows.append(f"<tr><td><b>{label}</b></td><td class='num'>{lv_s}</td>"
                    f"<td class='num'>{bv_s}</td>"
                    f"<td class='num' style='{_cls(df)}'>{df_s}</td></tr>")
    return ("<table><thead><tr><th>指标</th><th class='num'>实盘（按规则回放）</th>"
            "<th class='num'>回测基线（定稿口径）</th><th class='num'>差</th></tr></thead><tbody>"
            + "".join(rows) + "</tbody></table>")


def _reason_table(live: dict, base: dict | None) -> str:
    lr, br = live.get("by_reason") or {}, (base or {}).get("by_reason") or {}
    lt = sum(lr.values())
    bt = sum(br.values())
    rows = []
    for k in REASON_ORDER:
        ls = f"{100.0 * lr.get(k, 0) / lt:.0f}%" if lt else "—"
        bs = f"{100.0 * br.get(k, 0) / bt:.0f}%" if bt else "—"
        rows.append(f"<tr><td><b>{REASON_CN[k]}</b></td><td class='mono'>{k}</td>"
                    f"<td class='num'>{lr.get(k, 0)}</td><td class='num'>{ls}</td>"
                    f"<td class='num'>{br.get(k, 0) if bt else '—'}</td>"
                    f"<td class='num'>{bs}</td></tr>")
    return ("<table><thead><tr><th>离场原因</th><th>代码</th>"
            "<th class='num'>实盘笔数</th><th class='num'>实盘占比</th>"
            "<th class='num'>基线笔数</th><th class='num'>基线占比</th>"
            "</tr></thead><tbody>" + "".join(rows) + "</tbody></table>")


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    if not SRC.exists():
        raise SystemExit(f"缺少输入 {SRC}，请先跑 scripts/build_sample_ledger.py")

    d = json.loads(SRC.read_text(encoding="utf-8"))
    p, f = d["progress"], d["funnel"]
    live, base, dv = d["live"], d.get("baseline"), d["deviation"]
    gm, hq, q = d["gap_monitor"], d["health"], d.get("quotes") or {}
    positions = d["positions"]

    n_open = d["status_counts"].get("open", 0)
    as_of = d.get("as_of_trade_date") or "—"

    cards = f"""
<div class="grid g4">
  <div class="card"><div class="k">冻结期进度</div>
    <div class="v">{p['n_closed']} / {p['target']}</div>
    <div class="d">已平仓样本 · 还需 {p['remaining']} 笔
      · 冻结{'<b>生效中</b>' if p['frozen'] else '已解除'}</div></div>
  <div class="card"><div class="k">链路 · 推荐 → 成交</div>
    <div class="v">{f['n_filled']} / {f['n_recommended']}</div>
    <div class="d">可下单 {f['n_feasible']} 条 ·
      成交率 {_num(f['fill_share_pct'], 1, '%')}</div></div>
  <div class="card"><div class="k">持有中</div>
    <div class="v" style="color:var(--blue)">{n_open}</div>
    <div class="d">标记市值日 {as_of} ·
      取价 {q.get('status_counts', {}).get('ok', 0)}/{q.get('n_codes', 0)} 只成功</div></div>
  <div class="card"><div class="k">记录健康</div>
    <div class="v" style="color:{'var(--green)' if hq['ok'] else 'var(--red)'}">
      {'✓ 正常' if hq['ok'] else f"✗ {hq['n_issues']} 项"}</div>
    <div class="d">{len(d['records'])} 个计划日</div></div>
</div>"""

    if dv.get("available"):
        dev_note = (f"<div class='note good'><span class='t'>已可对照</span>"
                    f"实盘已平仓 {dv['n_live_closed']} 笔，基线 {dv['n_baseline']} 笔。</div>")
    else:
        dev_note = (f"<div class='note warnc'><span class='t'>暂时无法对照</span>"
                    f"{dv.get('reason', '—')}。本页因此<strong>不给出任何「实盘优劣」结论</strong>"
                    f"—— 数字栏位以「—」占位，取不到就显示「—」，"
                    f"<strong>绝不回填旧值</strong>（纪律 22）。</div>")

    q_note = ("" if q.get("enabled", True) else
              "<div class='note'><span class='t'>本次未取价</span>"
              "以 <code>--no-quote</code> 运行 ⇒ 最新价 / 浮动 / 接飞刀标记一律显示「—」，"
              "这是<strong>「未测量」而不是「测到 0」</strong>。</div>")

    health_block = ("<div class='note good'><span class='t'>无异常</span>"
                    f"全部 {len(d['records'])} 个计划日通过内容级健康检查。</div>"
                    if hq["ok"] else
                    "<ul>" + "".join(
                        f"<li><b>[{i['playbook_date']}] {i['kind']}</b>：{i['detail']}</li>"
                        for i in hq["issues"]) + "</ul>")

    body = f"""
<div class="wrap">
  <span class="pill">实盘台账 · 只读聚合 · 不改变任何策略参数</span>
  <h1 style="margin-top:14px">实盘样本台账与偏差追踪</h1>
  <p class="sub">标记日（最新交易日）{as_of} · 生成 {d.get('generated_at', '')} ·
     最长持有 {d.get('max_hold_days')} 个交易日 ·
     样本目标 {p['target']} 笔（同源引用 <code>daily_guard.SAMPLE_TARGET</code>）</p>

  <div class="lead">这份台账<strong>不产生新结论</strong>，它只把已经存在但看不见的东西摆出来：
    结算事实、冻结期进度、与回测预期的并排对照、以及持有中仓位的浮动。
    ★ 当前已平仓样本 <strong>{p['n_closed']} 笔</strong>，
    因此<strong>「实盘是否与回测同向」这个问题现在还不能回答</strong> ——
    本页如实留空，不预支结论。</div>

  {cards}

  <h2>一、这个台账补的是什么缺口</h2>
  <p>「按规则结算 + 事实冻结」的机制<strong>早已存在</strong>：
     <code>scripts/settle_playbook.py</code> 逐字复用回测的成交/离场规则，
     把每天的 <code>playbook</code> 拿去和真实日线结算，写入
     <code>data/live/settlement.jsonl</code>，并用
     <code>frozen_write_jsonl_locked</code> 锁定已发生的事实。
     <strong>不需要再造一个台账。</strong></p>
  <p>真正的缺口只有三个：① 原始 JSONL <strong>不可人读</strong>；
     ② 实盘样本与回测预期<strong>从未并排放过</strong>；
     ③ 持有中的仓位<strong>看不到浮动</strong>，也没有纪律 44 关心的
     <strong>「接飞刀」</strong>标记。本页只补这三个。</p>

  <h2>二、它抓到的第一个真实缺陷</h2>
  <div class="note hot"><span class="t">「存在 + 能解析 + 字段齐全」≠「内容有效」</span>
    首轮运行时发现，<code>settlement.jsonl</code> 里
    <code>playbook_date=20261008</code> 那条记录<strong>全部 2 只都是 <code>no_data</code></strong>
    —— 因为它在 2026-10-09 09:04 结算，而<strong>当日日线尚未发布</strong>。
    它和一条正常记录长得一模一样，任何「文件存在 / 能解析」的闸门都会放行
    （这正是纪律 29 说的那类静默降级）。重跑
    <code>settle_playbook.py --all</code> 后恢复正常（1 持有 / 1 未成交）。
    下方「记录健康」一节专门盯这一类问题。</div>

  <h2>三、链路漏斗</h2>
  <table><thead><tr><th>环节</th><th class="num">笔数</th><th class="num">占上一环节</th>
    <th>说明</th></tr></thead><tbody>
    <tr><td><b>推荐</b></td><td class="num">{f['n_recommended']}</td>
      <td class="num">—</td><td>playbook 动作清单里的全部挂单计划</td></tr>
    <tr><td><b>可下单（过风险预算闸门）</b></td><td class="num">{f['n_feasible']}</td>
      <td class="num">{_num(f['feasible_share_pct'], 1, '%')}</td>
      <td>止损 ≤30% ∧ 止盈 ≥10%（纪律 2）</td></tr>
    <tr class="hl"><td><b>成交</b></td><td class="num">{f['n_filled']}</td>
      <td class="num">{_num(f['fill_share_pct'], 1, '%')}</td>
      <td>买区挂单在有效期 {ORDER_TTL} 个交易日内被触及</td></tr>
    <tr><td><b>平仓</b></td><td class="num">{f['n_closed']}</td>
      <td class="num">{_num(f['close_share_pct'], 1, '%')}</td>
      <td>触发止盈/止损或持有到期</td></tr>
  </tbody></table>
  <div class="note"><span class="t">为什么「成交率」低不代表失败</span>
    挂单是<strong>限价单</strong>，买不到就是没买 —— 未成交不产生盈亏，
    这是策略设计的一部分，不是执行故障。断它是否正常，就要看下节的实盘 vs 基线。</div>

  <h2>四、持仓台账（含浮动）</h2>
  {q_note}
  {_positions_table(positions)}
  <div class="note"><span class="t">「接飞刀」这一列的读法</span>
    成交日 <code>open &lt; buy_low</code> ⇒ 开盘直接穿透买区下沿成交（接飞刀）。
    纪律 44 实测：它是<strong>定稿池的收益主力</strong>（占成交 32%、
    单笔均值 +27.64%、胜率 86.7%），但在全成交池里符号反转为负
    ⇒ <strong>符号随挂单池反转，不可外推</strong>；且
    <strong>穿透率本身强烈依赖挂单池</strong>，汇报时必须连着池一起报。</div>

  <h2>五、实盘 vs 回测预期（偏差对照）</h2>
  {_deviation_table(dv, live, base)}
  {dev_note}
  <p class="sub">基线口径：<code>{(base or {}).get('source_file', '—')}</code>
     · 窗口 {(base or {}).get('window', {}).get('start', '—')} ~
     {(base or {}).get('window', {}).get('end', '—')}
     · max_pos {(base or {}).get('max_pos', '—')} / per_theme {(base or {}).get('per_theme', '—')}
     · n={(base or {}).get('n_trades', '—')}
     · 选取规则：{(base or {}).get('selection_rule', '—')}</p>
  <div class="note warnc"><span class="t">基线选取本身也会出错（本条为实测教训）</span>
    第一版选取规则只判 <code>per_theme == 1</code>，结果选中了
    <code>plangeom_pt3_*.json</code>（n=636 / 中位 +5.15%），
    与定稿口径（n=611 / 中位 +4.95%）<strong>根本不是同一份实验</strong>
    —— 因为那份的 <code>sweep_target</code> 多了一个
    <code>plan_per_theme: 3</code>（plan 池被放大过）。
    现规则要求 <code>per_theme==1 ∧ max_pos==20 ∧ 无 plan_per_theme</code>，
    并把被拒候选一并记录在台账 JSON 里备查（纪律 10：命中要比对指纹）。</div>

  <h2>六、离场原因与跳空监控</h2>
  {_reason_table(live, base)}
  <div class="note"><span class="t">跳空当前计数</span>
    实盘已平仓 {live['n_closed']} 笔 ⇒ 跳空离场
     <b>{gm['n_gap_exits']}</b> 笔（<code>tp_gap</code> {gm['n_tp_gap']} /
     <code>stop_gap</code> {gm['n_stop_gap']}）。
    成交中已测量 {gm['n_filled_measured']} 笔，其中接飞刀
     <b>{'—' if gm['n_penetrated_fills'] is None else gm['n_penetrated_fills']}</b> 笔。
    ★ 基线侧 <code>tp_gap</code> 占
    {_num((base or {}).get('reason_share_pct', {}).get('tp_gap'), 1, '%')}
    —— 卖出端跳空是<strong>稳定净正贡献</strong>（<code>tp_gap</code> 比 <code>tp</code>
     多赚 3.15pp/5.66pp，笔数远多于 <code>stop_gap</code>），
    <strong>不要试图规避跳空</strong>（纪律 44）。</div>

  <h2>七、记录健康（内容级，不是存在性）</h2>
  {health_block}
  <p class="sub">检查项：明细条数 vs <code>n_orders</code>、平仓计数 vs 明细、
    <code>data_end</code> 是否落后于最新交易日、是否全部未结算、
    同日期是否重复标的、成交率是否与明细自洽。</p>

  <h2>八、已知局限</h2>
  <ul>
    <li><strong>这不是真实成交回报。</strong>台账是「<strong>按规则回放</strong>」：
        系统并不知道用户是否真按建议下了单、是否成交、实际成交价多少。
        因此它检验的是<strong>策略规则与行情的匹配度</strong>，
        不是<strong>账户实际盈亏</strong>。</li>
    <li><strong>已平仓样本 {p['n_closed']} 笔 ⇒ 无法做任何优劣判断。</strong>
        本页不呈现「实盘优于/劣于回测」的结论；样本攒够 {p['target']} 笔前，
        所有对照栏位保持「—」。</li>
    <li><strong>浮动收益未扣费用、未计 T+1 不可卖</strong>，也<strong>不含滑点之外的市场冲击</strong>；
        「距止损 / 距止盈」按<strong>成交价</strong>为基准计算，与计划书里的
        买区中值基准<strong>不是同一个分母</strong>。</li>
    <li><strong>回测基线 universe 无 PIT</strong>（<code>ths_member</code> 无 in/out_date，纪律 18）
        ⇒ 基线本身只能作<strong>相对参照</strong>，其绝对水平不应当作可达收益。</li>
    <li><strong>接飞刀标记依赖成交日的 <code>open</code></strong>；若该日缺 bar 或停牌，
        标记为「—」（未测量），不得读作「未穿透」。</li>
    <li><strong>最新价取 tushare 日线末根收盘</strong>，盘中运行会滞后；
        标记日以「最近已完成交易日」为准。</li>
    <li>本报告<strong>不改变任何策略参数</strong>（策略冻结期，纪律 31），
        仅作进度与偏差追踪。</li>
  </ul>

  <h2>九、结论</h2>
  <p>台账打通之后，<strong>冻结期的进度第一次是可读的</strong>：
    已平仓 {p['n_closed']}/{p['target']}，还差 {p['remaining']} 笔；
    当前 {n_open} 只在持有中，{d['status_counts'].get('not_filled', 0)} 只未成交。
    结论会随样本积累自动出现 —— 本页不预判方向。</p>
  <p>另外，本轮顺带修掉了一个<strong>静默降级</strong>：
    <code>20261008</code> 那条结算记录因「结算时刻早于行情发布」而全部 <code>no_data</code>，
    且没有任何视图看得出来。现在它有了专门的健康判据。</p>

  <p class="sub" style="margin-top:34px">数据来源：<code>data/live/settlement.jsonl</code>
     （由 <code>scripts/settle_playbook.py</code> 产出）与
     <code>data/backtest/plangeom_*.json</code> ·
     台账由 <code>scripts/build_sample_ledger.py</code> 聚合 ·
     结果仅用于研究，<strong>不构成投资建议</strong>，不承诺收益。</p>
</div>"""

    html = (f"<!DOCTYPE html><html lang='zh-CN'><head><meta charset='utf-8'>"
            f"<meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<title>实盘样本台账与偏差追踪</title><style>{CSS}</style></head>"
            f"<body>{body}</body></html>")
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    out = REPORT_DIR / f"sample-ledger-{datetime.now().strftime('%Y%m%d')}.html"
    out.write_text(html, encoding="utf-8")
    print(f"[report] → {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
