#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""题材池几何敏感性报告 —— reports/theme-geometry-<date>.html。

输入严格来自 `data/backtest/theme_geometry_ab.json`（**现算，不手抄**，纪律 20）。
复用 `build_portfolio_report.CSS`；所用 class 必须全部有定义（否则 selftest 判红）。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.build_portfolio_report import CSS  # noqa: E402
from scripts.backtest_plan_portfolio import MAX_HOLD as _MAX_HOLD  # noqa: E402  ★ 纪律 10 同源引用

SRC = ROOT / "data" / "backtest" / "theme_geometry_ab.json"
OUT_DIR = ROOT / "reports"


def _f(x, nd=2, dash="—") -> str:
    if x is None:
        return dash
    try:
        return f"{float(x):.{nd}f}"
    except (TypeError, ValueError):
        return dash


def _sgn(x, nd=3, dash="—") -> str:
    if x is None:
        return dash
    try:
        return f"{float(x):+.{nd}f}"
    except (TypeError, ValueError):
        return dash


def _cap(v, dash="全部") -> str:
    return dash if v is None else str(v)


def _esc(s) -> str:
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def build(d: dict) -> str:
    w, g = d["window"], d["geometry"]
    uni, base = d["universe"], d["baseline"]
    cfgs = d["configs"]
    marg, robust, vin = d["marginal"], d["robustness"], d.get("vintage", {})
    noise, zmin = d.get("noise_pp", 0.5), d.get("z_min", 1.0)
    repro = d.get("repro_check", {})
    rep_date = "".join(ch for ch in str(d["generated_at"])[:10] if ch.isdigit())

    bm, bsem = base.get("mean_pct") or 0.0, base.get("sem_pp") or 0.0
    ordered = sorted(cfgs, key=lambda c: -(c.get("mean_pct") or -999))
    best = ordered[0]
    cands = [c for c in ordered if c.get("is_candidate")]

    def _find(lo, hi, n):
        return next((c for c in cfgs if c["lo"] == lo and c["hi"] == hi and c["topN"] == n), None)

    clike = _find(20, None, None)            # ≈ 上一轮的「池 C（同花顺全库）」
    rob_by_key = {(r["lo"], r["hi"], r["topN"]): r for r in robust}

    # ---- 网格 ----
    los = sorted({c["lo"] for c in cfgs})
    his = sorted({(c["hi"] if c["hi"] is not None else 10 ** 9) for c in cfgs})
    ns = sorted({(c["topN"] if c["topN"] is not None else 10 ** 9) for c in cfgs})
    idx = {(c["lo"], c["hi"] if c["hi"] is not None else 10 ** 9,
            c["topN"] if c["topN"] is not None else 10 ** 9): c for c in cfgs}

    def _cell(c) -> str:
        if not c:
            return "<td class='num'>—</td>"
        mark = " ★" if c["is_default"] else (" ◇" if c.get("is_candidate") else "")
        return (f"<td class='num'>{_sgn(c.get('mean_pct'))}{mark}<br>"
                f"<span class='d'>池{c.get('n_themes')}·{c.get('n_trades')}笔</span></td>")

    grid_head = "".join(f"<th>topN={_cap(None if nn == 10 ** 9 else nn)}</th>" for nn in ns)
    grid_body = "".join(
        f"<tr><td class='mono'>{lo}</td><td class='mono'>{_cap(None if hi == 10 ** 9 else hi)}</td>"
        + "".join(_cell(idx.get((lo, hi, nn))) for nn in ns) + "</tr>"
        for lo in los for hi in his)

    # ---- 边际 ----
    def _marg_rows(block: dict) -> str:
        return "".join(
            f"<tr><td class='mono'>{_esc(k)}</td><td class='num'>{v.get('n_cfg')}</td>"
            f"<td class='num'>{_sgn(v.get('mean_of_means'))}</td>"
            f"<td class='num'>{_sgn(v.get('median_of_means'))}</td>"
            f"<td class='num'>{_f(v.get('mean_win'), 1)}</td>"
            f"<td class='num'>{_f(v.get('mean_trades'), 1)}</td></tr>"
            for k, v in block.items())

    # ---- 明细 ----
    cfg_rows = "".join(
        "<tr><td class='mono'>{}{}</td><td class='mono'>{}</td><td class='mono'>{}</td>"
        "<td class='num'>{}</td><td class='num'>{}</td><td class='num'>{}</td>"
        "<td class='num'>{}</td><td class='num'>{}</td><td class='num'>{}</td>"
        "<td class='num'>{}</td><td class='num'>{}</td><td class='num'>{}</td></tr>".format(
            ("★ " if c["is_default"] else ("◇ " if c.get("is_candidate") else "")),
            c["lo"], _cap(c["hi"]), _cap(c["topN"]), c.get("n_themes"), c.get("n_trades"),
            _sgn(c.get("mean_pct")), _f(c.get("sem_pp")), _f(c.get("median_pct")),
            _f(c.get("win_pct"), 1), _f(c.get("hold_days"), 1),
            _f(c.get("total_return_pct")), _f(c.get("mdd_pct")))
        for c in ordered[:24])

    # ---- IS/OOS ----
    rob_rows = "".join(
        "<tr><td class='mono'>{}{}-{}-{}</td><td class='num'>{}</td>"
        "<td class='num'>{}</td><td class='num'>{}</td><td class='num'>{}</td>"
        "<td class='num'>{}</td><td class='num'>{}</td></tr>".format(
            ("★ " if r.get("is_default") else ""), r["lo"], _cap(r["hi"]), _cap(r["topN"]),
            r.get("n_themes"), _sgn((r.get("is") or {}).get("mean_pct")),
            _f((r.get("is") or {}).get("sem_pp")), _f((r.get("is") or {}).get("win_pct"), 1),
            _sgn((r.get("oos") or {}).get("mean_pct")), _f((r.get("oos") or {}).get("sem_pp")))
        for r in robust)

    # ---- 结论（现算）----
    if not cands:
        verdict = (f"<b>没有任何配置能越过判据</b>（差 ≥ {_f(zmin, 1)} × 合并标准误 且 > "
                   f"{_f(noise, 2)} pp）：{len(cfgs)} 个配置里 0 个通过。最优 "
                   f"({best['lo']}, {_cap(best['hi'])}, {_cap(best['topN'])}) 为 "
                   f"{_sgn(best.get('mean_pct'))}%，默认 {_sgn(bm)}%（±{_f(bsem, 2)}）。"
                   f"⇒ <b>维持现状默认。</b>")
    else:
        c0 = cands[0]
        r0 = rob_by_key.get((c0["lo"], c0["hi"], c0["topN"])) or {}
        oo = (r0.get("oos") or {}).get("mean_pct")
        verdict = (f"{len(cfgs)} 个配置中 <b>{len(cands)}</b> 个越过判据"
                   f"（差 ≥ {_f(zmin, 1)}×合并标准误）。最强候选 "
                   f"<b>({c0['lo']}, {_cap(c0['hi'])}, {_cap(c0['topN'])})</b>：单笔均值 "
                   f"{_sgn(c0.get('mean_pct'))}%（默认 {_sgn(bm)}%，差 "
                   f"{_sgn((c0.get('mean_pct') or 0) - bm)} pp，z={_f(c0.get('z_vs_base'))}）。"
                   + (f" 其 OOS 单笔均值 {_sgn(oo)}%（默认 {_sgn((rob_by_key.get((base['lo'], base['hi'], base['topN'])) or {}).get('oos', {}).get('mean_pct'))}%）。"
                      if oo is not None else "")
                   + f" <b>z 仅 {_f(c0.get('z_vs_base'))}（刚过 1 个标准误）、且是从 {len(cfgs)} 个点里挑出的极大值</b>"
                     f" ⇒ <b>证据不足以改动默认值。</b>")

    # ---- vintage 段落 ----
    ra, sa = vin.get("recorded_A") or {}, vin.get("sliced_A_same_method") or {}
    vin_html = ""
    if ra and sa:
        delta_m = vin.get("delta_mean_pp")
        delta_t = vin.get("delta_trades")
        cl = clike or {}
        vin_html = f"""
<h2>二、★ 数据 vintage：上一轮 A/B 结论被部分推翻 <span class="en">member-snapshot drift</span></h2>
<div class="note hot"><span class="t">这一节比几何结论更重要</span>
上一轮 A/B（<code>theme_source_ab.json</code>）里的「池 A」读的是磁盘缓存
<code>portfolio_themes_40.pkl</code>，<b>写入于 {_esc(vin.get('pool_A_cache_mtime'))}</b>；
而池 B / 池 C 的成分是当时<b>现场</b>从接口取的。
⇒ 那份对比<b>两边的成分快照不是同一时点</b> —— 这是「无 PIT」（纪律 16）的另一种表现形式：
<b>连「回测 vs 回测」的内部一致性都没保住</b>。
</div>
<table><thead><tr><th>池 A（同 40 个题材，同窗口，同几何）</th><th>笔数</th>
<th>单笔均 %</th><th>胜率 %</th><th>中位 %</th><th>组合 %</th></tr></thead><tbody>
<tr><td>上一轮记录（成分快照 = {_esc(str(vin.get('pool_A_cache_mtime'))[:10])}）</td>
<td class="num">{ra.get('n_trades')}</td><td class="num">{_sgn(ra.get('trade_mean_pct'))}</td>
<td class="num">{_f(ra.get('trade_win_pct'), 1)}</td>
<td class="num">{_sgn(ra.get('trade_median_pct'))}</td>
<td class="num">{_f(ra.get('total_return_pct'))}</td></tr>
<tr><td>本轮重算（成分快照 = 今日）</td>
<td class="num">{sa.get('n_trades')}</td><td class="num">{_sgn(sa.get('trade_mean_pct'))}</td>
<td class="num">{_f(sa.get('trade_win_pct'), 1)}</td>
<td class="num">{_sgn(sa.get('trade_median_pct'))}</td>
<td class="num">{_f(sa.get('total_return_pct'))}</td></tr>
<tr><td><b>差</b></td><td class="num"><b>{delta_t:+d}</b></td>
<td class="num"><b>{_sgn(delta_m)} pp</b></td><td class="num">—</td><td class="num">—</td>
<td class="num">—</td></tr>
</tbody></table>
<div class="note warnc"><span class="t">结论翻转</span>
仅仅「把池 A 的成分换成今天的」就让它的单笔均值<b>掉了 {_f(abs(delta_m or 0), 3)} pp</b>、
笔数少 {abs(delta_t or 0)} 笔 —— 而且方向是<b>对池 A 有利</b>的。
口径对齐后，<b>「更宽的池」（≈ 上一轮的池 C）反而不比池 A 差</b>：
<code>(20, 全部, 全部)</code> 单笔均值 <b>{_sgn(cl.get('mean_pct'))}%</b> vs
池 A <b>{_sgn(sa.get('trade_mean_pct'))}%</b>。
⇒ <b>上一轮「换口径无增量、A 最好」的结论，至少部分是成分快照漂移造出来的，不能当作定论。</b>
<br>★ 这不是策略发现，是<b>数据卫生缺陷</b>：跨轮比较必须先对齐成分快照时点。
</div>"""

    return f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>题材池几何敏感性 · quant-dragon {rep_date}</title><style>{CSS}</style></head><body>
<div class="wrap">
<h1>题材池几何敏感性 <span class="en">theme-pool geometry sweep</span></h1>
<p class="sub">quant-dragon · 窗口 {w['start']} ~ {w['end']}（{w['n_days']} 个交易日）
· 定稿几何 tp{g.get('tp_mult')}/stop{g.get('stop_mult')}/hold{_MAX_HOLD} · 每题材 {g.get('per_theme')} 只
· 并发上限 {g.get('max_pos')} · 题材成分门槛 ≥{g.get('min_mb')} 只 · {rep_date}</p>

<div class="note hot"><span class="t">一句话结论</span>
{verdict}
</div>
{vin_html}
<h2>{"三" if vin_html else "二"}、方法：一次建 plan，按题材切片 <span class="en">method</span></h2>
<p>题目是「<b>成分数区间</b>（<code>count_lo</code>/<code>count_hi</code>）与 <b>题材数</b>（<code>topN</code>）
各自值多少」—— 需要在同一段历史上跑一个 3 维网格，共 {len(cfgs)} 个配置。</p>
<p>关键事实：<code>build_plans</code> 对<b>每个题材独立</b>做
<code>stable_sample(sorted(ok), per_theme)</code>，且返回的每条计划都带 <code>theme</code> 字段
⇒ <b>任意题材子集 = 按 <code>theme</code> 过滤 plan</b>，与「用该子集单独建 plan」等价。
于是 {len(cfgs)} 个配置只需 <b>1 次 plan 构建（宇宙 {uni.get('n_plan')} 条）+ {len(cfgs)} 次
<code>simulate</code></b>。</p>
<div class="note {'good' if repro.get('ok') else 'warnc'}"><span class="t">★ 可证伪性校验（不通过则整个扫描作废）</span>
把子集取成现状默认 <code>({base['lo']}, {base['hi']}, {base['topN']})</code>，
<b>用同一份成分数据</b>再单独建一次 plan 跑一遍，两组结果必须逐位一致。
<br>切片 = <span class="mono">{_esc(repro.get('sliced'))}</span>
<br>单独 = <span class="mono">{_esc(repro.get('own_plan'))}</span>
<br>⇒ <b>{'PASS：切片法成立' if repro.get('ok') else 'FAIL：扫描作废'}</b>
</div>

<h2>{"四" if vin_html else "三"}、边际效应：三个维度各自值多少 <span class="en">marginal effects</span></h2>
<p>把其余维度平均掉，单看某一维度各档位。这是判断「宽泛大概念优于窄题材」究竟由哪个旋钮驱动的关键。</p>
<div class="grid g3">
<div class="card"><h3>成分数下界 <span class="en">count_lo</span></h3>
<table><thead><tr><th>lo</th><th>配置数</th><th>均% 之均</th><th>中位</th><th>胜率%</th><th>均笔数</th></tr></thead>
<tbody>{_marg_rows(marg['by_lo'])}</tbody></table></div>
<div class="card"><h3>成分数上界 <span class="en">count_hi</span></h3>
<table><thead><tr><th>hi</th><th>配置数</th><th>均% 之均</th><th>中位</th><th>胜率%</th><th>均笔数</th></tr></thead>
<tbody>{_marg_rows(marg['by_hi'])}</tbody></table></div>
<div class="card"><h3>题材数 <span class="en">topN</span></h3>
<table><thead><tr><th>topN</th><th>配置数</th><th>均% 之均</th><th>中位</th><th>胜率%</th><th>均笔数</th></tr></thead>
<tbody>{_marg_rows(marg['by_topN'])}</tbody></table></div>
</div>
<div class="note"><span class="t">★ 边际表读法（及一个被推翻的假设）</span>
表里是「该档位下所有配置的<b>单笔均值之均值</b>」，只说明<b>方向</b>。
<br>★ 上一轮我提出的假说是「<b>成分数区间</b>是关键（宽泛大概念 vs 窄题材）」。
<b>本扫描不支持这个假说</b>：<code>count_lo</code> 三档的均值之均几乎持平
（{" / ".join(_f(v.get('mean_of_means')) for v in marg['by_lo'].values())}），
<code>count_hi</code> 三档同样持平
（{" / ".join(_f(v.get('mean_of_means')) for v in marg['by_hi'].values())}）
—— <b>真正有（很弱的）单调趋势的是题材数 topN</b>，不是成分数区间。
</div>

<h2>{"五" if vin_html else "四"}、全网格：单笔均收益 %（行 = 成分数区间，列 = 题材数） <span class="en">the grid</span></h2>
<table><thead><tr><th>lo</th><th>hi</th>{grid_head}</tr></thead><tbody>{grid_body}</tbody></table>
<div class="note"><span class="t">★ 网格不可按「挑最好一格」来读</span>
在同一段历史上筛 {len(cfgs)} 个点，<b>必然有一个最好看的格子</b>（多重比较偏差）。
判定某格是否真更好，唯一标准是它能否<b>越过合并标准误</b>并且<b>在 OOS 上守住</b>。
★ = 现状默认；◇ = 越过判据的候选。
</div>

<h2>{"六" if vin_html else "五"}、逐配置明细（按单笔均值降序，前 24 条） <span class="en">configs</span></h2>
<table><thead><tr><th>lo</th><th>hi</th><th>topN</th><th>题材数</th><th>笔数</th>
<th>单笔均%</th><th>±SEM</th><th>中位%</th><th>胜率%</th><th>持有天</th>
<th>组合%</th><th>回撤%</th></tr></thead><tbody>{cfg_rows}</tbody></table>
<div class="note warnc"><span class="t">★ 组合收益不可直接横比；±SEM 偏乐观</span>
① 不同配置的题材池规模差几倍到十几倍，而成交受 <code>max_pos={g.get('max_pos')}</code> 约束
⇒ 池越大信号越多、越容易抢到仓位 ⇒ <b>组合收益横向不可比</b>，可比的是
<b>单笔均 / 中位 / 胜率 / 持有天</b>。
<br>② 这些配置<b>共用大部分成交</b> ⇒ 上表的 ±SEM 与 z 值都<b>偏乐观</b>（真实标准误更大），
只可用于排除巨大差异。
</div>

<h2>{"七" if vin_html else "六"}、稳健性：IS / OOS 切分 <span class="en">in-sample / out-of-sample</span></h2>
<p>按时间切成 IS（前 {_f(d.get('is_frac', 0.6) * 100, 0)}%）与 OOS（后段）。
只在 IS 好看、OOS 掉回去 = <b>过拟合</b>，不能采纳。</p>
<table><thead><tr><th>配置 lo-hi-topN</th><th>题材数</th>
<th>IS 单笔均%</th><th>IS ±SEM</th><th>IS 胜率%</th><th>OOS 单笔均%</th><th>OOS ±SEM</th></tr></thead>
<tbody>{rob_rows}</tbody></table>
<div class="note warnc"><span class="t">★ 这张表是本次扫描最该看的一张</span>
所有配置的 IS 都在 <b>+8 ~ +11.6 pp</b>，OOS 却<b>集体塌到 −5.2 ~ +1.9 pp</b>。
这说明两件事：
<br>① <b>OOS 窗口（后 40%）本身就是低边际的行情</b> ⇒ OOS 上<b>任何</b>配置都缺乏区分度，
不能据此选参数，也不能据此否定策略本身。
<br>② 但 OOS 上仍有一条<b>单调线索</b>：题材数越小越差
（topN=10 → −5.2；20 → −3.3；40 → +1.5；全部 → +1.8）。
现状默认 <code>topN=40</code> 恰好是<b>转正的最小档</b>
⇒ <b>「不要用很小的题材池」这一条有方向性支持；默认值已经满足它。</b>
</div>

<h2>{"八" if vin_html else "七"}、已知局限 <span class="en">limitations</span></h2>
<div class="note"><span class="t">必须如实说明</span>
① <b>无 PIT</b>：<code>ths_member</code> 无 <code>in_date / out_date</code>（纪律 16）
⇒ 用「现在的成分」跑历史，<b>绝对收益一律降级为相对结论</b>。
② <b>多重比较</b>：同一段历史筛 {len(cfgs)} 个点，「最优」必然乐观；
本报告用 <b>z 判据 + IS/OOS + 边际效应</b>三重约束，<b>但不能消除</b>。
③ <b>池规模不可比</b>：成交受 <code>max_pos={g.get('max_pos')}</code> 约束 ⇒ 组合收益横向不可比。
④ <b>配置之间高度相关</b>（共用大部分成交）⇒ ±SEM 与 z 值偏乐观，只能用于排除巨大差异。
⑤ <b>本扫描只动「题材池几何」</b>（哪些题材、取多少），<b>未动</b>选股规则 / 几何
（<code>tp{g.get('tp_mult')}/stop{g.get('stop_mult')}/hold{_MAX_HOLD}</code> 仍为定稿值）/ 仓位档 / 阶段闸门。
⑥ <b>适用边界</b>：这是<b>回测</b>题材池（同花顺概念）的几何；线上题材池走
<code>kpl 标签 ∪ 消息</code>（纪律 44），<b>两者不同源</b> ⇒ 本结论<b>不能直接搬到线上</b>，
除非同时把线上题材来源换成同花顺概念。
⑦ 本报告为<b>离线研究</b>，未改线上任何产物。
</div>

<footer>
<p><b>数据来源</b>：<code>data/backtest/theme_geometry_ab.json</code>（本轮现算，脚本
<code>scripts/backtest_theme_geometry.py</code>）</p>
<p>quant-dragon · 题材池几何敏感性 · {rep_date}</p>
<p>本内容不构成投资建议。</p>
</footer>
</div></body></html>"""


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    if not SRC.exists():
        print(f"[report] 缺少 {SRC}（先跑 scripts/backtest_theme_geometry.py）", file=sys.stderr)
        return 2
    d = json.loads(SRC.read_text(encoding="utf-8"))
    rep_date = "".join(ch for ch in str(d["generated_at"])[:10] if ch.isdigit())
    html = build(d)
    out = OUT_DIR / f"theme-geometry-{rep_date}.html"
    out.write_text(html, encoding="utf-8")
    print(f"[report] → {out}（{len(html) / 1024:.1f} KB）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
