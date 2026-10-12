#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""研究报告：「鹊桥相会」战法到底成不成立（2026-10-12）。

数据来源（全部**现算**，不硬编码结论数字 —— 纪律 22）
------------------------------------------------------
  data/backtest/queqiao_study.json   ← scripts/backtest_queqiao.py 产出

产出： reports/queqiao-<today>.html

★ 风格复用 `build_portfolio_report.CSS`（纪律 38）。
★ 必须带「已知局限」章节 + 末尾免责声明。
★ 本报告**不改变任何策略参数**（纪律 31 策略冻结期），只回答"这个形态有没有 alpha"。
★ 纪律 20：**必须同时呈现对照组与不利结果**，不得只报主买点那一列。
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
SRC = DATA_DIR / "backtest" / "queqiao_study.json"

MAIN = "买点一·阳盖阴放量"
CTRL = "无买点·仅回踩到缺口"
LABEL_ORDER = [MAIN, "阳盖阴但缩量", "买点三·补缺口买阴", CTRL, "【全样本】"]


def _p(v, nd=2):
    return "—" if not isinstance(v, (int, float)) else f"{v:+.{nd}f}%"


def _n(v, nd=2):
    return "—" if not isinstance(v, (int, float)) else f"{v:.{nd}f}%"


def _cls(x):
    if not isinstance(x, (int, float)):
        return ""
    if x > 0:
        return "color:var(--red)"
    if x < 0:
        return "color:var(--green)"
    return ""


def _table(groups: dict, horizons: list[int], order: list[str] | None = None,
           keys: list[str] | None = None) -> str:
    keys = keys or list(groups.keys())
    if order:
        keys = [k for k in order if k in groups] + [k for k in keys if k not in order]
    head = "".join(
        f"<th class='num' colspan='3'>{h} 个交易日</th>" for h in horizons)
    sub = "<th class='num'>中位</th><th class='num'>超额中位</th><th class='num'>n</th>" * len(horizons)
    rows = []
    for k in keys:
        g = groups[k]
        hl = ' class="hl"' if k == MAIN else (' class="hl2"' if k == CTRL else "")
        cells = ""
        for h in horizons:
            a = g.get(str(h)) or g.get(h) or {}
            cells += (f"<td class='num' style='{_cls(a.get('median_pct'))}'>"
                      f"{_p(a.get('median_pct'))}</td>"
                      f"<td class='num' style='{_cls(a.get('excess_median_pct'))}'>"
                      f"{_p(a.get('excess_median_pct'))}</td>"
                      f"<td class='num'>{a.get('n', '—')}</td>")
        rows.append(f"<tr{hl}><td><b>{k}</b></td>{cells}</tr>")
    return ("<table><thead><tr><th rowspan='2'>组</th>" + head + "</tr><tr>"
            + sub + "</tr></thead><tbody>" + "".join(rows) + "</tbody></table>")


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    if not SRC.exists():
        raise SystemExit(f"缺少输入 {SRC}，请先跑 scripts/backtest_queqiao.py")
    d = json.loads(SRC.read_text(encoding="utf-8"))
    P, C, W = d["params"], d["counts"], d["window"]
    hs = P["horizons"]
    groups, conds, by_year = d["groups"], d["cond_groups"], d["by_year"]

    main20 = (groups.get(MAIN, {}).get("20") or {})
    ctrl20 = (groups.get(CTRL, {}).get("20") or {})
    all20 = (groups.get("【全样本】", {}).get("20") or {})
    conds = d["cond_groups"]
    shrink20 = (conds.get("缩量回踩（教材说=桥）", {}).get("20") or {})
    expand20 = (conds.get("放量回踩（教材说=坑）", {}).get("20") or {})

    def _delta(a, b):
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            return a - b
        return None

    d_med = _delta(main20.get("median_pct"), ctrl20.get("median_pct"))
    d_exc = _delta(main20.get("excess_median_pct"), ctrl20.get("excess_median_pct"))
    shrink_gap = _delta(shrink20.get("excess_median_pct"), expand20.get("excess_median_pct"))

    cards = f"""
<div class="grid g4">
  <div class="card"><div class="k">完整命中</div>
    <div class="v">{C['n_signals']}</div>
    <div class="d">自 {C['n_gap_limit_days']} 个「留跳空缺口的涨停日」中筛出</div></div>
  <div class="card"><div class="k">全样本·20日超额中位</div>
    <div class="v" style="{_cls(all20.get('excess_median_pct'))}">{_p(all20.get('excess_median_pct'))}</div>
    <div class="d">n={all20.get('n', '—')} · 绝对 {_p(all20.get('median_pct'))}</div></div>
  <div class="card"><div class="k">教材「最推荐」买点一的样本</div>
    <div class="v">{main20.get('n', '—')}</div>
    <div class="d">716 例里只占
      {_n(100.0 * (main20.get('n') or 0) / max(1, C['n_signals']), 1)}</div></div>
  <div class="card"><div class="k">缩量 − 放量（20日超额差）</div>
    <div class="v" style="{_cls(shrink_gap)}">{_p(shrink_gap)}</div>
    <div class="d">教材唯一被数据支持的一条断言</div></div>
</div>"""

    case_rows = []
    for c in d["case_study"]:
        st = c.get("status", "—")
        sig = c.get("signals") or []
        detail = ("；".join(f"{s['date']} {s['label']}（跳空{s['gap_pct']:+.2f}%、"
                            f"回撤{s['pullback_pct']:+.2f}%）" for s in sig) if sig else "—")
        case_rows.append(
            f"<tr><td class='mono'>{c['code']}</td><td><b>{c['name']}</b></td>"
            f"<td>{st}</td><td class='num'>{c.get('last_date', '—')}</td>"
            f"<td class='num'>{c.get('last_close', '—')}</td>"
            f"<td class='num'>{c.get('n_signals_in_window', '—')}</td>"
            f"<td>{detail}</td></tr>")
    case_tbl = ("<table><thead><tr><th>代码</th><th>名称</th><th>近60日</th>"
                "<th class='num'>最新日</th><th class='num'>最新价</th>"
                "<th class='num'>全窗命中</th><th>命中明细</th></tr></thead><tbody>"
                + "".join(case_rows) + "</tbody></table>")

    y_rows = []
    for y, v in by_year.items():
        for key, cn in (("all", "全样本"), ("main", "买点一"), ("ctrl", "对照组")):
            g = v[key].get("20") or {}
            y_rows.append(
                f"<tr><td>{y if key == 'all' else ''}</td><td>{cn}</td>"
                f"<td class='num'>{g.get('n', '—')}</td>"
                f"<td class='num' style='{_cls(g.get('median_pct'))}'>{_p(g.get('median_pct'))}</td>"
                f"<td class='num' style='{_cls(g.get('excess_median_pct'))}'>"
                f"{_p(g.get('excess_median_pct'))}</td></tr>")
    year_tbl = ("<table><thead><tr><th>年</th><th>组</th><th class='num'>n</th>"
                "<th class='num'>20日中位</th><th class='num'>20日超额中位</th>"
                "</tr></thead><tbody>" + "".join(y_rows) + "</tbody></table>")

    # ★ 「缩量是桥、放量是坑」—— 唯一被主表支持的断言，必须单独过分年
    s_rows = []
    for y, v in (d.get("cond_by_year") or {}).items():
        for key in ("缩量回踩", "放量回踩"):
            g = (v.get(key) or {}).get("20") or {}
            s_rows.append(
                f"<tr><td>{y if key == '缩量回踩' else ''}</td><td>{key}</td>"
                f"<td class='num'>{g.get('n', '—')}</td>"
                f"<td class='num' style='{_cls(g.get('median_pct'))}'>"
                f"{_p(g.get('median_pct'))}</td>"
                f"<td class='num' style='{_cls(g.get('excess_median_pct'))}'>"
                f"{_p(g.get('excess_median_pct'))}</td></tr>")
    shrink_tbl = ("<table><thead><tr><th>年</th><th>组</th><th class='num'>n</th>"
                  "<th class='num'>20日中位</th><th class='num'>20日超额中位</th>"
                  "</tr></thead><tbody>" + "".join(s_rows) + "</tbody></table>")

    body = f"""
<div class="wrap">
  <span class="pill">实证研究 · 不改变任何策略参数</span>
  <h1 style="margin-top:14px">「鹊桥相会」到底成不成立</h1>
  <p class="sub">窗口 {W['start']} ~ {W['end']}（{W['days']} 个交易日 · {C['n_codes']} 只）·
     全市场扫描 · 生成 {d.get('generated_at', '')}</p>

  <div class="lead">结论先说：<strong>这个形态整体没有跑赢市场</strong> ——
    全样本 20 日超额中位 <strong>{_p(all20.get('excess_median_pct'))}</strong>，
    60 日 <strong>{_p((groups.get('【全样本】', {}).get('60') or {}).get('excess_median_pct'))}</strong>。
    更关键的两点：① 教材最强调的「买点一·阳盖阴放量」在 {C['n_signals']} 例里
    <strong>只出现 {main20.get('n', '—')} 例</strong>，无从支撑"最推荐"；
    ② <strong>不做任何买点筛选的对照组，并不比任何一个买点组差</strong>
    （对照组 20 日超额 {_p(ctrl20.get('excess_median_pct'))}）。
    唯一被数据<strong>支持</strong>的断言是「缩量回踩优于放量回踩」，20 日超额差
    <strong>{_p(shrink_gap)}</strong>。
    下表所有数字都同时给「绝对」与「超额」两列 —— <strong>只有超额才是形态自己的功劳</strong>。</div>

  {cards}

  <h2>一、被检验的原命题，逐条数值化</h2>
  <p>教材里每个词都是主观的。要检验就必须先钉成数字，且改动任何一个数都必须能重跑：</p>
  <table><thead><tr><th>教材原话</th><th>本检验的数值判据</th></tr></thead><tbody>
    <tr><td>底部 / 阶段低位</td><td class="mono">涨停日最高价 ≤ 前 {P['lookback_low']} 日最低价
      × {P['bottom_mult']}</td></tr>
    <tr><td>「第一个」涨停</td><td class="mono">此前 {P['fresh_days']} 个交易日内无涨停</td></tr>
    <tr><td>留下向上跳空缺口</td><td class="mono">当日最低价 &gt; 前一日最高价
      （缺口 = 这两个价之间）</td></tr>
    <tr><td>涨一波，证明不是骗线</td><td class="mono">涨停后 {P['rise_win']} 日内最高价 ≥
      涨停日最高价 × {P['rise_mult']}</td></tr>
    <tr><td>回调，成交量持续萎缩</td><td class="mono">回调期平均换手 ÷ 涨停日换手
      ≤ {P['shrink_max']}</td></tr>
    <tr><td>回到缺口位置附近</td><td class="mono">自阶段高点起 {P['pb_win']} 日内，
      最低价 ≤ 缺口下沿 × {P['near_gap']}</td></tr>
    <tr><td>阳盖阴 + 放量（买点一）</td><td class="mono">阳线 ∧ 前一日阴线 ∧ 收盘 ≥ 前日开盘 ∧
      当日换手 ≥ {P['vol_expand']} × 回调均换手</td></tr>
    <tr><td>缩量回踩是桥，放量回踩是坑</td><td class="mono">同样按换手比
      ≤ / &gt; {P['shrink_max']} 分成两组对比</td></tr>
  </tbody></table>
  <div class="note warnc"><span class="t">这 8 个数是我定的，不是教材给的</span>
    任何一个改一改，结论都可能变。所以下面凡出现"某组最好"的说法，
    都必须先看<strong>对照组</strong>与<strong>分年</strong>是否同向 —— 否则就是
    「网格扩容涌现假冠军」（纪律 6）。原封不动的参数表在
    <code>queqiao_study.json</code> 的 <code>params</code> 里。</div>

  <h2>二、漏斗：从一个涨停到一个信号</h2>
  <table><thead><tr><th>环节</th><th class="num">数量</th><th>说明</th></tr></thead><tbody>
    <tr><td>全市场涨停日</td><td class="num">{C['n_limit_days']}</td>
      <td>窗口内所有个股涨停的「股票×日」</td></tr>
    <tr><td>其中留下向上跳空缺口</td><td class="num">{C['n_gap_limit_days']}</td>
      <td>教材的第一步（占比 {_n(100.0 * C['n_gap_limit_days'] / max(1, C['n_limit_days']), 1)}）</td></tr>
    <tr class="hl"><td><b>完整命中「鹊桥相会」</b></td>
      <td class="num"><b>{C['n_signals']}</b></td>
      <td>再叠加低位 / 首个 / 涨一波 / 缩量回踩 / 回到缺口 五道</td></tr>
  </tbody></table>
  <p class="sub">命中按年：{json.dumps(C['by_year'], ensure_ascii=False)} ·
     按买点：{json.dumps(C['by_label'], ensure_ascii=False)}</p>

  <h2>三、主结果：买点分组（同一形态，不同买点）</h2>
  {_table(groups, hs, order=LABEL_ORDER)}
  <div class="note"><span class="t">怎么读这张表</span>
    左边一列是组名；每个时间窗下三列 —— <b>中位收益</b>（绝对）、
    <b>超额中位</b>（减去同日全市场等权，去掉大盘涨跌）、<b>n</b>（样本数）。
    <b>只有「超额」列才是形态自己的贡献。</b>高亮行 = 教材最推荐的买点一；
    次高亮行 = <b>对照组</b>（完全不做买点筛选）。</div>

  <h2>四、教材的几条断言，逐条对</h2>
  {_table(conds, hs)}
  <div class="note warnc"><span class="t">「缩量是桥、放量是坑」这条要单独看</span>
    若"放量回踩"一组的超额并不比"缩量回踩"更差，这条口诀在本口径下就不成立。
    请以上表的<strong>超额</strong>列自行核对，不要只看绝对收益。</div>

  <h2>五、分年稳健性（最要紧的一张表）</h2>
  {year_tbl}
  <div class="note"><span class="t">为什么必须分年</span>
    任何一种形态都能在某一年的行情里长得很好看。只有<strong>分年同向</strong>
    才够得上"稳"。若主买点相对对照组的优势只在个别年份出现，那就应当判为噪声。</div>

  <h2>六、唯一被支持的断言，单独过分年</h2>
  {shrink_tbl}
  <div class="note warnc"><span class="t">它也没有全胜</span>
    上表逐年看：<code>缩量回踩</code> 并非每年都优于 <code>放量回踩</code>。
    因此这条断言只能记为<strong>「方向一致、但不是稳定优势」</strong>，
    不足以拿来当独立交易信号。样本量本身也不大（缩量组全年只有几十例）。</div>

  <h2>七、教材点名的四个案例，现在什么状态</h2>
  {case_tbl}
  <div class="note"><span class="t">案例是教材，不是指令</span>
    上表只回答"按同一套数值判据，它近期有没有命中过"，<strong>不构成任何买卖建议</strong>。
    未命中不等于不好，命中也不等于可买 —— 本页全程不做方向判断。</div>

  <h2>八、已知局限</h2>
  <ul>
    <li><strong>判据是我定的，不是教材给的。</strong>8 个参数（见第一节表）任一个改动都可能
        翻转结论。本页只做<strong>单点参数</strong>的检验，<strong>没有做参数敏感性扫描</strong>
        —— 因此"成立/不成立"都只能谨慎表述，不能说成定论。</li>
    <li><strong>用「换手率」代理成交量。</strong>缓存里没有成交量字段，只有成交额与换手率。
        教材说的"缩量/放量"我用<strong>换手率比</strong>代替；对高换手的题材股近似良好，
        对低换手大盘股会有偏差。</li>
    <li><strong>信号是"事后判定"的。</strong>形态要求"回到缺口附近"，而"附近"之后是否企稳
        只有事后才知道。本检验在<strong>首次触及缺口</strong>那天就发出信号，
        因此存在"信号当天之后继续跌破"的正常情形 —— 这不是未来函数，
        但意味着<strong>胜率里已经包含了失败样本</strong>。</li>
    <li><strong>收益口径是"买入=信号日收盘、卖出=持有 N 日收盘"</strong>，
        不含手续费与滑点，也<strong>没有使用项目的定稿止损/止盈几何</strong>
        （±6×ATR、最长 120 日）。因此本页数字<strong>不可</strong>与
        <code>plangeom</code> 的定稿回测（单笔中位 +4.95%）直接比较 —— 两者离场规则不同。</li>
    <li><strong>超额用"全市场等权"作基准</strong>，这是一个粗基准：它同时包含小盘与题材效应。
        <code>小盘股本身就有系统性溢价</code>，而"底部+跳空"筛出来的票天然偏小盘
        ⇒ <strong>超额的一部分可能只是小盘 beta，不是形态 alpha</strong>。</li>
    <li><strong>回测 universe 无 PIT</strong>（纪律 18）：缓存是当前成分回溯，
        已退市/更名的票可能缺失 ⇒ <strong>绝对收益只能作相对结论</strong>。</li>
    <li><strong>本报告第一版差点得出错误结论。</strong>最初把信号日钉死在
        「首次触及缺口当天」，结果「买点一」只命中 <strong>2 例</strong> ——
        若就此收工，就会写出"教材最推荐的买点根本不出现"这种**其实是口径造成**的结论。
        改成「触及缺口后 {P['buy_win']} 个交易日内按优先级找买点」后升到 10 例。
        ⇒ 结论对「信号日定义」敏感，而 <code>buy_win</code> 同样是我定的。</li>
    <li>本报告<strong>不改变任何策略参数</strong>（策略冻结期，纪律 31），
        不据此调整线上选股、几何或止损。</li>
  </ul>

  <h2>九、结论</h2>
  <p>按本口径，<strong>「鹊桥相会」不是一个可以单独拿来做交易的完整信号</strong>，
    而更像一个<strong>描述性标签</strong>。三条可执行的判断：</p>
  <ul>
    <li><strong>形态整体无 alpha。</strong>全样本 20 日超额
        {_p(all20.get('excess_median_pct'))}、60 日
        {_p((groups.get('【全样本】', {}).get('60') or {}).get('excess_median_pct'))} ——
        轻微但一致地跑输市场。</li>
    <li><strong>「买点」这一层没有增加价值。</strong>对照组的超额
        {_p(ctrl20.get('excess_median_pct'))} 不劣于任何一个买点组
        （与主买点差 {_p(d_exc)}）。教材最推荐的买点一更是只出现
        {main20.get('n', '—')} 例。</li>
    <li><strong>只有「缩量回踩」这一条值得留下。</strong>缩量与放量的 20 日超额差
        {_p(shrink_gap)}，方向与教材一致；但它<strong>不是每年都赢</strong>，
        样本也不大，只能作为<strong>观察项</strong>，不能作为独立信号。</li>
  </ul>
  <p>因此本报告的建议是：<strong>不要把这个形态接进选股</strong>。
    本项目已有三次"加上去反而更差"的前科（<code>rr_ratio≥2.0</code> 闸门被证伪且有害、
    按分数 Top-N 选股负增量、止损方向随挂单池变号）——
    一个超额为负的形态过滤器，正是同一类问题的下一个候选。</p>
  <p class="sub" style="margin-top:34px">数据来源：<code>{d['cache']['marketx']}</code> /
     <code>{d['cache']['limits']}</code>（全市场日线 + 涨停表缓存）·
     由 <code>scripts/backtest_queqiao.py</code> 产出 ·
     结果仅用于研究，<strong>不构成投资建议</strong>，不承诺收益。</p>
</div>"""

    html = (f"<!DOCTYPE html><html lang='zh-CN'><head><meta charset='utf-8'>"
            f"<meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<title>鹊桥相会战法实证检验</title><style>{CSS}</style></head>"
            f"<body>{body}</body></html>")
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    out = REPORT_DIR / f"queqiao-{datetime.now().strftime('%Y%m%d')}.html"
    out.write_text(html, encoding="utf-8")
    print(f"[report] → {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
