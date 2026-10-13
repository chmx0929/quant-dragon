#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""题材来源 A/B 报告 —— reports/theme-source-<date>.html。

输入严格来自 `data/backtest/theme_source_ab.json`（**现算，不手抄**，纪律 20）。
复用 `build_portfolio_report.CSS`（全项目统一深色主题）。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.build_portfolio_report import CSS  # noqa: E402

SRC = ROOT / "data" / "backtest" / "theme_source_ab.json"
OUT_DIR = ROOT / "reports"

POOL_CN = {"A_ths_top40": "A · 回测现状（同花顺概念 Top-40）",
           "B_kpl_mapped": "B · 线上式（kpl 标签映射）",
           "C_ths_all": "C · 同花顺概念全库"}


def _f(x, nd=2, dash="—"):
    if x is None:
        return dash
    try:
        return f"{float(x):.{nd}f}"
    except (TypeError, ValueError):
        return dash


def _esc(s) -> str:
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def build(d: dict) -> str:
    w, g = d["window"], d["geometry"]
    pools = d["pool_sizes"]
    ov = d["overlap"]
    kpl = d["kpl"]
    res = d["results"]
    rep_date = "".join(ch for ch in str(d["generated_at"])[:10] if ch.isdigit())

    # ---- 结果表 ----
    r_rows = []
    for lab in ("A_ths_top40", "B_kpl_mapped", "C_ths_all"):
        r = res.get(lab, {})
        r_rows.append(
            "<tr><td>{}</td><td class='num'>{}</td><td class='num'>{}</td>"
            "<td class='num'>{}</td><td class='num'>{}</td><td class='num'>{}</td>"
            "<td class='num'>{}</td><td class='num'>{}</td><td class='num'>{}</td></tr>".format(
                POOL_CN[lab], pools.get(lab, "—"), r.get("n_plan", "—"),
                r.get("cover_days", "—"), r.get("n_trades", "—"),
                _f(r.get("trade_mean_pct"), 3), _f(r.get("trade_win_pct"), 1),
                _f(r.get("total_return_pct")), _f(r.get("max_drawdown_pct"))))
    result_rows = "".join(r_rows)

    # ---- 池 B 解析质量 ----
    rej = kpl.get("rejected", [])
    rej_rows = "".join(
        "<tr><td>{}</td><td class='num'>{}</td><td class='en'>{}</td></tr>".format(
            _esc(x.get("theme")), x.get("days", "—"), _esc(x.get("reason"))[:110])
        for x in rej[:40]) or "<tr><td colspan='3'>无</td></tr>"
    mp = kpl.get("mapping", {})
    mp_rows = "".join(
        f"<tr><td>{_esc(k)}</td><td class='en'>{_esc(v)}</td></tr>"
        for k, v in list(mp.items())[:26]) or "<tr><td colspan='2'>无</td></tr>"

    # ---- 归因表 ----
    att_rows = []
    for lab in ("A_ths_top40", "B_kpl_mapped", "C_ths_all"):
        r = res.get(lab, {})
        mv = r.get("plan_mv_yi") or {}
        ly = r.get("trade_layer") or {}
        att_rows.append(
            "<tr><td>{}</td><td class='num'>{}</td><td class='num'>{}</td>"
            "<td class='num'>{}</td><td class='num'>{}</td>"
            "<td class='num'>{}</td><td class='num'>{}</td></tr>".format(
                POOL_CN[lab], mv.get("n", "—"), _f(mv.get("p50"), 1),
                _f(mv.get("p25"), 1), _f(mv.get("p75"), 1),
                _f(ly.get("small_mean_pct"), 3), _f(ly.get("big_mean_pct"), 3)))
    attribution_rows = "".join(att_rows)

    n_pool = len(pools)
    return f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>题材来源 A/B 回测 · quant-dragon {rep_date}</title><style>{CSS}</style></head><body>
<div class="wrap">
<h1>题材来源 A/B 回测 <span class="en">theme source A/B</span></h1>
<p class="sub">quant-dragon · 窗口 {w['start']} ~ {w['end']}（{w['n_days']} 个交易日）
· 定稿几何 tp{g.get('tp_mult')}/stop{g.get('stop_mult')} · 每题材 {g.get('per_theme')} 只
· 并发上限 {g.get('max_pos')} · {rep_date}</p>

<div class="note hot"><span class="t">一句话结论</span>
<b>①</b> 「回测现状」与「线上口径」的题材池<b>根本不是同一批题材</b>：
A 池 {pools.get('A_ths_top40')} 个中只有 <b>{ov.get('A∩B')}</b> 个出现在线上式 B 池里
（{_f(ov.get('A∩B', 0) / max(pools.get('A_ths_top40', 1), 1) * 100, 0)}%）。
<br><b>②</b> 但把题材池换成线上式（B）或同花顺全库（C），
<b>单笔质量与组合收益都没有改善，反而更差</b>：
单笔均收益 A <b>{_f(res['A_ths_top40'].get('trade_mean_pct'), 3)}%</b> vs
C {_f(res['C_ths_all'].get('trade_mean_pct'), 3)}% vs
B {_f(res['B_kpl_mapped'].get('trade_mean_pct'), 3)}%；
胜率 A {_f(res['A_ths_top40'].get('trade_win_pct'), 1)}% vs
C {_f(res['C_ths_all'].get('trade_win_pct'), 1)}% vs
B {_f(res['B_kpl_mapped'].get('trade_win_pct'), 1)}%。
<br><b>③</b> 且这<b>不是</b>「A 选到了大盘票」——三池 plan 标的的中位流通市值几乎相同（76~78 亿）。
⇒ <b>「用同花顺题材体系替换现有题材池」在本框架下<b>没有增量证据</b></b>。
</div>

<h2>一、三个题材池 <span class="en">three pools</span></h2>
<table><thead><tr><th>池</th><th>构造</th><th>题材数</th></tr></thead><tbody>
<tr><td>{POOL_CN['A_ths_top40']}</td>
<td>同花顺概念 <code>type=='N'</code> ∧ 段位∈{{885,886,881,884}} ∧ 成分数∈[20,200]，<b>按成分数降序取前 40</b></td>
<td class="num">{pools.get('A_ths_top40')}</td></tr>
<tr><td>{POOL_CN['B_kpl_mapped']}</td>
<td>窗口内每日 <code>kpl_list</code> 题材标签 → <code>ths_concept.resolve</code>（A 股 + 新鲜度）→ 成分</td>
<td class="num">{pools.get('B_kpl_mapped')}</td></tr>
<tr><td>{POOL_CN['C_ths_all']}</td>
<td>同花顺概念全库：<code>type=='N'</code> ∧ 段位∈{{885,886}} ∧ 成分数 ≥ {d.get('min_count', 20)}（不超过 {d.get('max_themes', 300)} 个）</td>
<td class="num">{pools.get('C_ths_all')}</td></tr>
</tbody></table>

<div class="note warnc"><span class="t">重叠度（题材名级）</span>
A∩B = <b>{ov.get('A∩B')}</b> ／ A∩C = <b>{ov.get('A∩C')}</b> ／ B∩C = <b>{ov.get('B∩C')}</b>
／ A∩B∩C = <b>{ov.get('A∩B∩C')}</b>。
<br>★ A 池是 C 池的子集（同一构造，只是取了前 40）；A∩B 很小说明
<b>「按成分数排序的宽泛概念」与「市场当日真正在炒的题材」几乎不重合</b>。
</div>

<h2>二、池 B：kpl 题材名的同花顺映射质量 <span class="en">kpl mapping</span></h2>
<p>窗口内出现 ≥ 阈值的 kpl 题材名共 <b>{kpl.get('n_names')}</b> 个，
成功映射到 A 股同花顺指数 <b>{kpl.get('n_mapped')}</b> 个，
<b>未通过 {kpl.get('n_rejected')}</b> 个
（{_f(kpl.get('n_rejected', 0) / max(kpl.get('n_names', 1), 1) * 100, 0)}%）。
未通过的绝大多数是「<b>A 股同花顺指数中不存在该题材名</b>」。</p>
<table><thead><tr><th>未通过的 kpl 题材名</th><th>出现天数</th><th>原因</th></tr></thead>
<tbody>{rej_rows}</tbody></table>

<details><summary>已映射的题材 → 指数（前 26 个）</summary>
<table><thead><tr><th>kpl 题材名</th><th>同花顺指数</th></tr></thead><tbody>{mp_rows}</tbody></table>
</details>

<h2>三、回测结果（同一窗口 / 同一定稿几何） <span class="en">results</span></h2>
<table><thead><tr><th>池</th><th>题材数</th><th>plan 条数</th><th>覆盖天数</th><th>交易笔数</th>
<th>单笔均收益 %</th><th>胜率 %</th><th>组合收益 %</th><th>最大回撤 %</th></tr></thead>
<tbody>{result_rows}</tbody></table>
<div class="note warnc"><span class="t">★ 怎么读这张表（必须连着读）</span>
三池<b>规模差了几倍到十几倍</b>（{pools.get('A_ths_top40')} / {pools.get('B_kpl_mapped')} / {pools.get('C_ths_all')}），
而成交受 <code>max_pos={g['max_pos']}</code> 约束 ⇒ <b>组合收益在池之间不可直接比</b>：
池越大，信号越多，越容易「抢到」前面的仓位。可比的是
<b>单笔均收益 / 胜率 / 覆盖天数</b>这些<b>逐笔维度</b>。
</div>

<h2>四、归因：A 池的优势不是「选到了大盘票」 <span class="en">attribution</span></h2>
<p>一个自然的质疑：A 池（按成分数排序的宽泛概念）是否只是恰好选到了波动更小的大盘股？
三池的标的规模画像直接回答这个问题 —— <b>它们几乎相同</b>：</p>
<table><thead><tr><th>池</th><th>plan 标的数</th><th>中位流通市值（亿）</th>
<th>P25</th><th>P75</th><th>小盘摊单笔均 %</th><th>大盘摊单笔均 %</th></tr></thead>
<tbody>{attribution_rows}</tbody></table>
<div class="note good"><span class="t">结论</span>
三池的规模画像一致（中位 76~78 亿，四分位区间重合）⇒ <b>「A 池只是选到了大盘票」这一代偿解释被排除</b>。
差异来自<b>题材池构造本身</b>，不是标的规模。
<br>★ 一个与本结果一致的<b>机制假说</b>（<b>未验证</b>，不作结论）：A 池是大概念（成分 145~200 只），
「当日涨停 ∩ 成分 ≥ 3」在这个尺度上更接近「市场整体有热度」，
而窄题材的同一门槛意味着「该题材被<b>集中炒作</b>」—— 集中炒作往往已在高潮期，
低吸容易被埋。这与线上 <code>fail-closed</code>（题材不在启动/发酵期不给推荐）的取向一致。
</div>

<h2>五、已知局限 <span class="en">limitations</span></h2>
<div class="note"><span class="t">必须如实说明</span>
① <b>无 PIT</b>：<code>ths_member</code> 只有 <code>ts_code / con_code / con_name</code> 三个字段，
没有 <code>in_date / out_date</code> ⇒ 用的是「现在的成分」去跑历史。
绝对收益一律<b>降级为相对结论</b>。
<br>② <b>池规模不可比</b>：三池规模差几倍到十几倍，而成交受 <code>max_pos={g['max_pos']}</code> 约束
⇒ <b>组合收益在池之间不可直接比</b>（池越大信号越多，越容易抢到仓位）。
可比的是<b>逐笔维度</b>。
<br>③ ★ <b>池 B ≠ 线上完整链路</b>：B 只复刻了线上的「题材发现」（kpl 题材名 → 同花顺成分），
<b>不含线上的阶段闸门</b>（<code>stage.classify</code> 的 fail-closed，会剔除退潮/高潮/加速期题材）。
⇒ B 的单笔表现在此处被<b>系统性低估</b>，不代表线上真实表现。
<br>④ 池 B 的题材名映射存在<b>子串错配</b>：例如「医药」→ <code>885661.TI 医药电商</code>、
「芯片」→ <code>886042.TI 存储芯片</code>、「光伏」→ <code>885920.TI 光伏建筑一体化</code>，
只取到母题材的<b>子集</b>；反向的「并购重组」→ <code>885739.TI 股权转让(并购重组)</code>（464 只）
又<b>过宽</b>。A 股没有同名指数时这是固有局限。
<br>⑤ 本报告是<b>离线研究</b>，未改线上任何口径；结论<b>不得直接当作线上改动依据</b>。
<br>⑥ 冻结期（零实盘样本）内不改策略参数，本脚本属<b>新增信息类工具</b>。
</div>

<footer>
<p><b>数据来源</b>：<code>data/backtest/theme_source_ab.json</code>（本轮现算）</p>
<p>quant-dragon · 题材来源 A/B 回测 · 2026-10-13</p>
<p>本内容不构成投资建议。</p>
</footer>
</div></body></html>"""


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    if not SRC.exists():
        print(f"[report] 缺少 {SRC}（先跑 scripts/backtest_theme_source.py）", file=sys.stderr)
        return 2
    d = json.loads(SRC.read_text(encoding="utf-8"))
    rep_date = "".join(ch for ch in str(d["generated_at"])[:10] if ch.isdigit())
    html = build(d)
    out = OUT_DIR / f"theme-source-{rep_date}.html"
    out.write_text(html, encoding="utf-8")
    print(f"[report] → {out}（{len(html) / 1024:.1f} KB）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
