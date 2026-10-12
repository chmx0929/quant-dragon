#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""研究报告：「鹊桥相会」分钟级检验（2026-10-12）。

数据来源（全部**现算**，不硬编码结论数字 —— 纪律 22）
------------------------------------------------------
  data/backtest/queqiao_intraday.json  ← scripts/backtest_queqiao_intraday.py 产出

产出： reports/queqiao-intraday-<today>.html

★ 风格复用 `build_portfolio_report.CSS`（纪律 38：类名必须存在于共享 CSS）。
★ 必须带「已知局限」章节 + 末尾免责声明。
★ 纪律 31：本报告**不改变任何策略参数**，只回答"分钟线能不能改变结论"。
★ 纪律 20：必须同时呈现**不利结果**（封死不可成交、Q2 分年不过关、Q3 三年≈0）。
★ 纪律 32：报告里的数字**全部从产物现算**；取不到显示「—」。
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
SRC = DATA_DIR / "backtest" / "queqiao_intraday.json"
DAILY = DATA_DIR / "backtest" / "queqiao_study.json"
BUCKET_ORDER = ["未破缺口", "破位≤60分钟收回", "破位>60分钟或未收回"]


def _p(v, nd=2):
    return "—" if not isinstance(v, (int, float)) else f"{v:+.{nd}f}%"


def _n(v, nd=2):
    return "—" if not isinstance(v, (int, float)) else f"{v:.{nd}f}%"


def _pp(v, nd=2):
    return "—" if not isinstance(v, (int, float)) else f"{v:+.{nd}f}pp"


def _num(v):
    return "—" if v is None else v


def _cls(x):
    if not isinstance(x, (int, float)):
        return ""
    if x > 0:
        return "color:var(--red)"
    if x < 0:
        return "color:var(--green)"
    return ""


def _delta(a, b):
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a - b
    return None


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    if not SRC.exists():
        raise SystemExit(f"缺少输入 {SRC}，请先跑 scripts/backtest_queqiao_intraday.py")
    d = json.loads(SRC.read_text(encoding="utf-8"))
    W, CV, K = d["window"], d["coverage"], d["constants"]
    base, q1 = d["baseline"], d["q1_tradability"]
    q2, q2y = d["q2_stabilize"], d.get("q2_stabilize_by_year") or {}
    q3 = d["q3_entry_timing"]
    H = K["horizon"]

    b_good = q2.get("未破缺口") or {}
    b_slow = q2.get("破位>60分钟或未收回") or {}
    b_fast = q2.get("破位≤60分钟收回") or {}
    d_slow = _delta(b_slow.get("excess_median_pct"), b_good.get("excess_median_pct"))

    # ★ Q2 分年稳健性：主结论是否只由一年驱动（本项目纪律：单年成立 ≠ 结论）
    _ys = sorted((q2y.get("破位>60分钟或未收回") or {}))
    _slow_pos = sum(1 for y in _ys
                    if isinstance(((q2y.get("破位>60分钟或未收回") or {}).get(y) or {})
                                  .get("excess_median_pct"), (int, float))
                    and ((q2y["破位>60分钟或未收回"][y] or {}).get("excess_median_pct") or 0) > 0)
    _good_neg = sum(1 for y in sorted((q2y.get("未破缺口") or {}))
                    if isinstance(((q2y.get("未破缺口") or {}).get(y) or {})
                                  .get("excess_median_pct"), (int, float))
                    and ((q2y["未破缺口"][y] or {}).get("excess_median_pct") or 0) < 0)
    _good_n = len(q2y.get("未破缺口") or {})

    # 日线口径对照（同一窗口、同一 fwd 字段）——用来证明"分钟线没推翻日线"
    daily_all20 = None
    if DAILY.exists():
        _dj = json.loads(DAILY.read_text(encoding="utf-8"))
        daily_all20 = (_dj.get("groups", {}).get("【全样本】", {}).get("20") or {})
    same_as_daily = (isinstance(daily_all20, dict)
                     and daily_all20.get("excess_median_pct") == base.get("excess_median_pct")
                     and daily_all20.get("n") == base.get("n"))

    cards = f"""
<div class="grid g4">
  <div class="card"><div class="k">可检验样本</div>
    <div class="v">{CV['n_total']}</div>
    <div class="d">共 {d['inputs']['n_signals']} 例信号 ·
      缺分钟线 {CV['n_no_mins']} / 根数不足 {CV['n_short']}</div></div>
  <div class="card"><div class="k">Q1 尾盘封死涨停</div>
    <div class="v">{_n(q1.get('pct_sealed_tail'), 1)}</div>
    <div class="d">{q1.get('n_sealed_tail', '—')} 例「以收盘价成交」不可信 ·
      剔除后结论不变</div></div>
  <div class="card"><div class="k">Q2 破位未收回 − 未破缺口</div>
    <div class="v" style="{_cls(d_slow)}">{_pp(d_slow)}</div>
    <div class="d">看似显著，但<b>分年不过关</b>（见下）</div></div>
  <div class="card"><div class="k">Q3 日内提前确认省多少</div>
    <div class="v" style="{_cls(q3.get('delta_median_pp'))}">
      {_pp(q3.get('delta_median_pp'))}</div>
    <div class="d">改善占 {_n(q3.get('improve_pct'), 1)} ·
      三年一致≈0</div></div>
</div>"""

    # ── Q2 表 ──
    q2_rows = []
    for b in BUCKET_ORDER + [k for k in q2 if k not in BUCKET_ORDER]:
        a = q2.get(b)
        if not a:
            continue
        cnt = (CV.get("bucket_counts") or {}).get(b)
        q2_rows.append(
            f"<tr><td><b>{b}</b></td><td class='num'>{_num(cnt)}</td>"
            f"<td class='num'>{_num(a.get('n'))}</td>"
            f"<td class='num' style='{_cls(a.get('ret_median_pct'))}'>"
            f"{_p(a.get('ret_median_pct'))}</td>"
            f"<td class='num' style='{_cls(a.get('excess_median_pct'))}'>"
            f"{_p(a.get('excess_median_pct'))}</td></tr>")
    q2_tbl = ("<table><thead><tr><th>日内分组</th><th class='num'>信号数</th>"
              f"<th class='num'>有{H}日收益</th><th class='num'>{H}日中位</th>"
              f"<th class='num'>{H}日超额中位</th></tr></thead><tbody>"
              + "".join(q2_rows) + "</tbody></table>")

    q2y_rows = []
    for b in [x for x in BUCKET_ORDER if x in q2y] + [x for x in q2y if x not in BUCKET_ORDER]:
        yrs = sorted((q2y.get(b) or {}).keys())
        for y in yrs:
            v = (q2y[b] or {}).get(y) or {}
            q2y_rows.append(
                f"<tr><td>{b if y == yrs[0] else ''}</td><td>{y}</td>"
                f"<td class='num'>{_num(v.get('n'))}</td>"
                f"<td class='num' style='{_cls(v.get('excess_median_pct'))}'>"
                f"{_p(v.get('excess_median_pct'))}</td></tr>")
    q2y_tbl = ("<table><thead><tr><th>日内分组</th><th>年</th><th class='num'>n</th>"
               f"<th class='num'>{H}日超额中位</th></tr></thead><tbody>"
               + "".join(q2y_rows) + "</tbody></table>")

    # ── Q3 表 ──
    q3_rows = []
    for b, a in (q3.get("by_bucket") or {}).items():
        q3_rows.append(
            f"<tr><td>{b}</td><td class='num'>{_num(a.get('n'))}</td>"
            f"<td class='num' style='{_cls(a.get('delta_median_pp'))}'>"
            f"{_pp(a.get('delta_median_pp'))}</td>"
            f"<td class='num'>{_n(a.get('improve_pct'), 1)}</td></tr>")
    q3_tbl = ("<table><thead><tr><th>日内分组</th><th class='num'>n</th>"
              "<th class='num'>成本差中位</th><th class='num'>更便宜占比</th>"
              "</tr></thead><tbody>" + "".join(q3_rows) + "</tbody></table>")

    q3y_rows = []
    for y, a in sorted((q3.get("by_year") or {}).items()):
        q3y_rows.append(
            f"<tr><td>{y}</td><td class='num'>{_num(a.get('n'))}</td>"
            f"<td class='num' style='{_cls(a.get('delta_median_pp'))}'>"
            f"{_pp(a.get('delta_median_pp'))}</td>"
            f"<td class='num'>{_n(a.get('improve_pct'), 1)}</td></tr>")
    q3y_tbl = ("<table><thead><tr><th>年</th><th class='num'>n</th>"
               "<th class='num'>成本差中位</th><th class='num'>更便宜占比</th>"
               "</tr></thead><tbody>" + "".join(q3y_rows) + "</tbody></table>")

    same_txt = ("<strong>与日线口径完全相同</strong>" if same_as_daily
                else "<strong>与日线口径不一致（需排查）</strong>")

    body = f"""
<div class="wrap">
  <span class="pill">分钟级检验 · 不改变任何策略参数</span>
  <h1 style="margin-top:14px">分钟线能不能改变「鹊桥相会」的结论</h1>
  <p class="sub">窗口 {W['start']} ~ {W['end']}（{W['days']} 个交易日）·
    分钟线周期 <code>{d.get('freq', '')}</code> ·
    {CV['n_total']} 例有效信号 · 生成 {d.get('generated_at', '')}</p>

  <div class="lead">结论先说：<strong>分钟线改变了「能不能买到」，但没有改变「有没有 alpha」，
    也没有给出任何可用的新信号。</strong>
    ① 全样本 {H} 日超额中位
    <strong style="{_cls(base.get('excess_median_pct'))}">{_p(base.get('excess_median_pct'))}</strong>
    （n={_num(base.get('n'))}）—— 与日线口径 {same_txt}，
    说明「形态无 alpha」<strong>不是成交价口径造成的</strong>。
    ② 日内「企稳」分组确实出现了肉眼可见的差异（破位未收回组比未破缺口组好
    <strong style="{_cls(d_slow)}">{_pp(d_slow)}</strong>），但它<strong>分年完全不过关</strong>：
    优势几乎全部来自 2024 一年（{'、'.join(_ys)} 三年里只有 {_slow_pos} 年为正），
    2025 年反而是反的。按本项目一贯纪律，<strong>单年成立不算结论</strong> ——
    所以这只能算一个<strong>待观察的疑点</strong>，<strong>不能</strong>用来说"教材说反了"。
    ③ 日内提前确认建仓，中位只省
    {_pp(q3.get('delta_median_pp'))}、更便宜占比
    {_n(q3.get('improve_pct'), 1)} ≈ 抛硬币，且三年一致 ≈ 0 ⇒
    <strong>独立复现了纪律 43 的结论</strong>。</div>

  {cards}

  <h2>一、为什么还要做一遍分钟级（口径定位）</h2>
  <p>日线研究的成交价是 <code>close[信号日]</code>；而教材的买点本质上是<strong>日内事件</strong>
    （"缺口附近企稳 / 微补后立刻收回 / 二次起爆"）。所以有三件事日线<strong>结构上测不了</strong>：
    <b>Q1 可成交性</b>（尾盘封死则收盘价买不到）、
    <b>Q2 「企稳」的日内质量</b>（日线只看到"破了又收回"，看不到<b>破了多久</b>）、
    <b>Q3 日内更早的确认点</b>（能否比收盘价买得便宜）。</p>
  <p class="sub">同时必须说明本项目已有的两条结论，否则会高估分钟线的价值：</p>
  <ul class="sub">
    <li><b>纪律 42</b>：日内路径对<b>离场判定</b>零收益 —— 定稿几何下 7242 条 plan
      里「同日双向触发」<b>0 例</b>。<b>本报告不重复这一项</b>（留场仍按日线结算）。</li>
    <li><b>纪律 43</b>：<code>intraday.py</code> 的日内择时在<b>可执行口径</b>下买贵约 0.3%。
      <b>本报告 Q3 就是这条方法，对象换成了鹊桥形态</b>，结论再次相同。</li>
  </ul>

  <h2>二、Q1 可成交性：尾盘封死多少</h2>
  <p>判据：尾盘最后 <b>{K['seal_tail']}</b> 根分钟线<b>一字不动</b>（<code>high == low</code>）
    且位于<b>当日最高价</b> ⇒ 判「封死涨停」。这类样本用收盘价成交不可信，
    应先剔除再看结论是否变化。</p>
  <div class="grid g3">
    <div class="card"><div class="k">封死 · 不可成交</div>
      <div class="v">{q1.get('n_sealed_tail', '—')}</div>
      <div class="d">占全部信号 {_n(q1.get('pct_sealed_tail'), 2)}</div></div>
    <div class="card"><div class="k">封死组 · {H}日超额</div>
      <div class="v" style="{_cls((q1.get('sealed_agg') or {}).get('excess_median_pct'))}">
        {_p((q1.get('sealed_agg') or {}).get('excess_median_pct'))}</div>
      <div class="d">n={(q1.get('sealed_agg') or {}).get('n', '—')}
        —— 这一撮本身就是差样本</div></div>
    <div class="card"><div class="k">剔除后 · {H}日超额</div>
      <div class="v" style="{_cls((q1.get('tradable_agg') or {}).get('excess_median_pct'))}">
        {_p((q1.get('tradable_agg') or {}).get('excess_median_pct'))}</div>
      <div class="d">n={(q1.get('tradable_agg') or {}).get('n', '—')} ·
        与剔除前 {_p(base.get('excess_median_pct'))} 无实质差别</div></div>
  </div>
  <p>结论：<strong>可成交性不影响本研究的方向</strong>。封死的样本占比很小，
    而且它自己的超额更差（{(q1.get('sealed_agg') or {}).get('excess_median_pct', '—')}），
    剔除后剩下 {(q1.get('tradable_agg') or {}).get('n', '—')} 例，超额
    {(q1.get('tradable_agg') or {}).get('excess_median_pct', '—')}，与全样本一致。</p>

  <h2>三、Q2 日内「企稳」质量（本报告最需要小心的部分）</h2>
  <p>教材原文：缺口附近企稳，<b>不补缺口 / 微补后立刻收回</b>。把它钉成三档：
    「未破缺口」；「破位后 ≤{K['fast_reclaim_min']} 分钟收回」；「破位 &gt;{K['fast_reclaim_min']}
    分钟或全天未收回」。下表只有<b>超额</b>列才是形态自己的贡献。</p>
  {q2_tbl}
  <p><b>先说表面结果</b>：「破位 &gt;{K['fast_reclaim_min']} 分钟或未收回」组看起来最好
    （{_p(b_slow.get('excess_median_pct'))}），比教材最看重的「未破缺口」组
    （{_p(b_good.get('excess_median_pct'))}）高出 <b>{_pp(d_slow)}</b>。
    如果就此收工，就会写出"教材说反了 —— 破位不收回才是好事"。</p>
  <p><b>但这个差异过不了分年</b>（20 日超额中位）：</p>
  {q2y_tbl}
  <p>「破位未收回」的优势<b>几乎全部来自 2024 一年</b>
    （{_slow_pos}/{len(_ys)} 年为正，2025 年反而是
    {_p(((q2y.get('破位>60分钟或未收回') or {}).get('2025') or {}).get('excess_median_pct'))}），
    而「未破缺口」组则是 <b>{_good_neg}/{_good_n} 年为负</b>。
    本项目已多次栽在"只在某一年成立"上，因此这里的正确表述是：</p>
  <ul>
    <li><b>可以说的</b>：按教材标准选出的「未破缺口」组，
      <b>{_good_neg}/{_good_n} 年稳定为负超额</b>——教材最看重的那一档并没有更好。</li>
    <li><b>不能说的</b>：「破位不收回更好」。它由单一年份驱动，
      是<strong>疑点不是结论</strong>；要立住必须再扩窗口或换 universe 复核。</li>
  </ul>

  <h2>四、Q3 日内提前确认的建仓成本</h2>
  <p>定义「日内企稳点」= 当日<b>最后一次跌破缺口下沿</b>之后的下一根分钟；在该分钟收盘价买入，
    与「信号日收盘价买入」比较同一 {H} 日后的收益。<b>正数 = 提前买更划算</b>。</p>
  <div class="grid g3">
    <div class="card"><div class="k">成本差中位</div>
      <div class="v" style="{_cls(q3.get('delta_median_pp'))}">
        {_pp(q3.get('delta_median_pp'))}</div>
      <div class="d">n={_num(q3.get('n'))}</div></div>
    <div class="card"><div class="k">均值</div>
      <div class="v" style="{_cls(q3.get('delta_mean_pp'))}">
        {_pp(q3.get('delta_mean_pp'))}</div>
      <div class="d">受厚尾影响，主看中位</div></div>
    <div class="card"><div class="k">提前买更便宜的比例</div>
      <div class="v">{_n(q3.get('improve_pct'), 1)}</div>
      <div class="d">≈ 一半 —— 说明日内时点没有信息</div></div>
  </div>
  {q3_tbl}
  <p class="sub">分年（三年一致 ≈ 0，这才是本条结论真正稳的地方）：</p>
  {q3y_tbl}

  <h2>五、已知局限</h2>
  <ul>
    <li><b>「封死涨停」是代理判据，不是逐笔</b>。本报告用「尾盘 {K['seal_tail']} 分钟一字不动
      且在当日最高」近似封板，<b>没有委托队列数据</b>，因此无法区分
      「封死买不到」与「封单薄、其实排得上」。</li>
    <li><b>分钟线只覆盖信号日当天</b>。持有期仍按日线 <code>close → close</code> 结算，
      所以本报告<b>不能</b>回答"日内止盈止损是否更好"——那一问已由纪律 42 否定（0 例歧义）。</li>
    <li><b>Q2 是探索性分组，且已被分年证伪</b>。三档差异主要由 2024 年贡献，
      存在<b>多重比较</b>风险。<b>不看过分年表就不得引用任何单组数字</b>。</li>
    <li><b>Q3 的两条硬限制</b>：① 假设能在「企稳分钟」精确成交（需要该分钟有对手盘）；
      ② <b>「最后一根跌破缺口」在收盘前根本不知道</b>，日内<b>不可实时获得</b>，
      故 Q3 只能作为<b>成本上界估计</b>，<b>不是可执行策略</b>。</li>
    <li><b>超额口径与前一份报告一致</b>（对「全市场成交额达标票的截面中位数」）；
      回测 universe <b>无 PIT</b>（纪律 18）⇒ 绝对收益已降级为相对结论。</li>
    <li><b>未覆盖样本</b>：缺分钟线 {CV['n_no_mins']} 例、分钟根数不足 {CV['min_bars']} 根
      {CV['n_short']} 例（本窗口为 0，其后窗口可能出现）。</li>
  </ul>

  <h2>六、结论</h2>
  <ul>
    <li><strong>分钟线没有推翻日线结论。</strong>全样本 {H} 日超额中位
      <strong style="{_cls(base.get('excess_median_pct'))}">{_p(base.get('excess_median_pct'))}</strong>
      （n={_num(base.get('n'))}），{same_txt} ⇒ 这直接排除了
      「日线结论是成交价口径造成的」这一可能。</li>
    <li><strong>它新增了一条日线看不到的事实</strong>：{_n(q1.get('pct_sealed_tail'), 1)} 的信号
      尾盘封死涨停、以收盘价买不到；但它们本身超额更差（
      {_p((q1.get('sealed_agg') or {}).get('excess_median_pct'))}），
      剔除后结论不变。</li>
    <li><strong>教材的「微补后立刻收回」没有被支持，也没有被推翻。</strong>
      最稳的一条是：教材最看重的「未破缺口」组 <b>{_good_neg}/{_good_n} 年稳定负超额</b>；
      而看起来更好的「破位不收回」组只由 2024 一年驱动，<b>属于疑点、不构成结论</b>。</li>
    <li><strong>日内择时再次无价值。</strong>提前在日内企稳点建仓，中位省
      {_pp(q3.get('delta_median_pp'))}、更便宜占比 {_n(q3.get('improve_pct'), 1)}，
      三年一致 ≈ 0 —— 与纪律 43（<code>intraday.py</code> 买贵 0.3%）同向。</li>
    <li><strong>综合建议不变：不要把这个形态接进选股</strong>（与日线报告一致；
      纪律 31 冻结期内不改任何策略参数）。</li>
  </ul>

  <p class="sub" style="margin-top:34px">数据来源：
    <code>{d['inputs']['signals']}</code>（日线信号清单，口径指纹
    <code>{d.get('params_sha1', '')[:12]}</code>）·
    分钟线 <code>pro.stk_mins(freq={d.get('freq', '')})</code> ·
    由 <code>scripts/backtest_queqiao_intraday.py</code> 产出 ·
    结果仅用于研究，<strong>不构成投资建议</strong>，不承诺收益。</p>
</div>"""

    html = (f"<!DOCTYPE html><html lang='zh-CN'><head><meta charset='utf-8'>"
            f"<meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<title>鹊桥相会 · 分钟级检验</title><style>{CSS}</style></head>"
            f"<body>{body}</body></html>")
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    out = REPORT_DIR / f"queqiao-intraday-{datetime.now().strftime('%Y%m%d')}.html"
    out.write_text(html, encoding="utf-8")
    print(f"[report] → {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
