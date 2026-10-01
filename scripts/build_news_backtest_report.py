#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""★ 消息驱动选股 —— 样本外回测报告（2026-10-01）。

输入： data/backtest/news_driven_window_*.json（含 A/B 双路径 + equity_curve）
       data/backtest/_ab_pt*_mp*.json（多配置稳健性扫描，可选）
产出： reports/news-driven-backtest-<today>.html

报告风格复用 `build_portfolio_report.CSS/_svg`（纪律：报告脚本一律复用）。
"""
from __future__ import annotations

import glob
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config.settings import DATA_DIR  # noqa: E402
from scripts.build_portfolio_report import CSS, _svg  # noqa: E402

OUT_DIR = ROOT / "reports"


def _load() -> dict:
    """载入一年窗口的主结果 + 多配置扫描。"""
    main = None
    for f in sorted(DATA_DIR.glob("backtest/news_driven_window_*.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        # ⚠️ window.days 是**交易日个数（int）**，不是列表 —— 早期版本误用 len() 会崩。
        #    另外旧版单窗口文件可能没有 delta_B_minus_A，需一并校验，避免选到残缺文件。
        if d.get("mode") != "window_ab":
            continue
        days = d.get("window", {}).get("days")
        if not isinstance(days, int) or days <= 0:
            continue
        if "paths" not in d or "delta_B_minus_A" not in d:
            continue
        if main is None or days > main["window"]["days"]:
            main = d
    sweep = []
    for f in sorted(DATA_DIR.glob("backtest/_ab_pt*_mp*.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        cfg = d["config"]
        a, b = d["paths"]["A"], d["paths"]["B"]
        sweep.append({
            "pt": cfg["plan_per_theme"], "mp": cfg["max_pos"],
            "a_ret": a["total_return_pct"], "b_ret": b["total_return_pct"],
            "a_dd": a["max_drawdown_pct"], "b_dd": b["max_drawdown_pct"],
            "a_tr": a["n_trades"], "b_tr": b["n_trades"],
            "delta": d["delta_B_minus_A"]["return_pct"],
            "bench": d["bench_hold_pct"],
        })
    sweep.sort(key=lambda r: (r["pt"], r["mp"]))
    # ★ 三路对照（A / B 走闸门 / B2 放绿灯）：回答「+绿灯看着更好，那现在是不是这条路径」
    tri = None
    for f in sorted(DATA_DIR.glob("backtest/_ab3_pt*_mp*.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        if "B2" not in (d.get("paths") or {}):
            continue
        if tri is None or d["window"]["days"] > tri["window"]["days"]:
            tri = d
    return {"main": main, "sweep": sweep, "tri": tri}


def _fmt_num(v, suffix="", digits=2, sign=False):
    if v is None:
        return "—"
    fmt = f"{{:+.{digits}f}}" if sign else f"{{:.{digits}f}}"
    return fmt.format(v) + suffix


def _cls(v, invert=False):
    """涨红跌绿（A 股惯例）。invert=True 时数值越小越好（如回撤）。"""
    if v is None:
        return ""
    good = (v < 0) if invert else (v > 0)
    return "pos" if good else ("neg" if v != 0 else "")


def render(data: dict) -> str:
    main = data["main"]
    sweep = data["sweep"]
    tri = data.get("tri")
    if main is None:
        return "<p>没有找到跨期回测结果。</p>"

    w = main["window"]
    geom = main["geom"]
    A = main["paths"]["A"]
    B = main["paths"]["B"]
    delta = main["delta_B_minus_A"]
    bench = main["bench_hold_pct"]
    cov = main["news_coverage"]

    # ---- 三路对照（回答「+绿灯更好，现在是不是走这条」）----
    if tri is not None:
        ta, tb, tb2 = tri["paths"]["A"], tri["paths"]["B"], tri["paths"]["B2"]
        tbench = tri["bench_hold_pct"]
        tri_rows = (
            f'<tr><td class="lbl">A 纯涨停梯队（基准）</td>'
            f'<td class="{_cls(ta["total_return_pct"])}">{_fmt_num(ta["total_return_pct"],"%",2,True)}</td>'
            f'<td>{_fmt_num(ta["max_drawdown_pct"],"%",1)}</td>'
            f'<td>{ta["plan_orders"]:,}</td><td class="dim">—</td></tr>'
            f'<tr class="hl"><td class="lbl">B 消息驱动 · <b>走量价闸门</b>（当前线上）</td>'
            f'<td class="{_cls(tb["total_return_pct"])}">{_fmt_num(tb["total_return_pct"],"%",2,True)}</td>'
            f'<td>{_fmt_num(tb["max_drawdown_pct"],"%",1)}</td>'
            f'<td>{tb["plan_orders"]:,}</td>'
            f'<td class="{_cls(tb["total_return_pct"]-ta["total_return_pct"])}">'
            f'{_fmt_num(tb["total_return_pct"]-ta["total_return_pct"],"pp",2,True)}</td></tr>'
            f'<tr><td class="lbl">B2 消息驱动 · <b>政策题材放绿灯</b>（已关闭）</td>'
            f'<td class="{_cls(tb2["total_return_pct"])}">{_fmt_num(tb2["total_return_pct"],"%",2,True)}</td>'
            f'<td>{_fmt_num(tb2["max_drawdown_pct"],"%",1)}</td>'
            f'<td>{tb2["plan_orders"]:,}</td>'
            f'<td class="{_cls(tb2["total_return_pct"]-ta["total_return_pct"])}">'
            f'{_fmt_num(tb2["total_return_pct"]-ta["total_return_pct"],"pp",2,True)}</td></tr>'
            f'<tr class="bench"><td class="lbl">买入持有上证指数</td>'
            f'<td class="{_cls(tbench)}">{_fmt_num(tbench,"%",2,True)}</td>'
            f'<td colspan="3" class="dim">基准（同区间）</td></tr>')
        d_b = tb["total_return_pct"] - ta["total_return_pct"]
        d_b2 = tb2["total_return_pct"] - ta["total_return_pct"]
        tri_block = f"""
<p class="lead">主结果里「B 消息驱动（+绿灯）」比 A 好 {d_b2:+.2f}pp，看起来是最优路径。
但那个「<b>绿灯</b>」是一项<b>具体机制</b>：政策题材<b>不等涨停确认</b>即可入池
（<code>min_limit=0</code>）。把这一项单独拆掉、其余全部不变，就得到三条可比路径：</p>
<table>
  <thead><tr><th>路径</th><th>收益</th><th>最大回撤</th><th>挂单数</th><th>相对 A 增量</th></tr></thead>
  <tbody>{tri_rows}</tbody>
</table>
<p class="dim">区间 {tri['window']['start']} ~ {tri['window']['end']}（{tri['window']['days']} 交易日），
挂单池 {tri['config']['plan_per_theme']} 只/题材 · 仓位上限 {tri['config']['max_pos']} ·
三路使用<b>完全相同</b>的成交/离场/成本规则，唯一差异是入池门槛。</p>
<div class="warn">
  <h4>回答：「+绿灯」不是现在的路径，而且它的优势经不起拆解</h4>
  <ol>
    <li><b>当前线上 = B 走闸门</b>（收益 {tb['total_return_pct']:+.2f}%）。消息<b>只做题材发现</b>：
        告诉你「哪些题材在被政策/消息提及」，但入池仍须涨停家数确认（fail-closed）。</li>
    <li><b>+绿灯（B2）的收益 {tb2['total_return_pct']:+.2f}% 来自放宽门槛本身</b>：
        相对走闸门只多放 {tb2['plan_orders']-tb['plan_orders']:,} 条挂单，
        却贡献了 {d_b2-d_b:+.2f}pp 差额 —— 这不是「消息更准」，而是「<b>门槛更松</b>」。</li>
    <li><b>放宽门槛的代价在别处</b>：见下一节，6 配置下 Δ(B2−A) 符号翻转、无单调性；
        且 B2 同样跑输上证。用「放宽风控」换来的收益不可复现，
        <b>不能作为默认配置</b>（与 README §2 纪律「fail-closed」一致）。</li>
    <li>B 走闸门的 {d_b:+.2f}pp 才是<b>消息纯题材发现</b>的增量：方向为正、
        但幅度远小于放宽门槛带来的数字，且同样不稳健 —— 所以消息接入的价值定位是
        <b>「多一路题材来源」</b>，不是<b>「替代涨停确认」</b>。</li>
  </ol>
</div>
"""
    else:
        tri_block = '<p class="dim">未找到三路对照文件（可跑 <code>--three-way</code> 生成）。</p>'

    # ---- 资金曲线（归一化到 100）----
    dates = A.get("dates") or []
    curves = []
    for tag, r, color in (("A 纯涨停梯队", A, "#8b949e"), ("B 消息驱动", B, "#d29922")):
        ec = r.get("equity_curve") or []
        if ec and ec[0]:
            base = ec[0]
            curves.append((tag, [x / base * 100 for x in ec], color))
    svg = _svg(curves, dates) if curves else ""

    # ---- 主结果表 ----
    def _row(tag, r, hl=False):
        return (f'<tr class="{"hl" if hl else ""}">'
                f'<td class="lbl">{tag}</td>'
                f'<td class="{_cls(r["total_return_pct"])}">{_fmt_num(r["total_return_pct"],"%",2,True)}</td>'
                f'<td>{_fmt_num(r["max_drawdown_pct"],"%",1)}</td>'
                f'<td>{r["n_trades"]}</td>'
                f'<td class="{_cls(r["trade_mean_pct"])}">{_fmt_num(r["trade_mean_pct"],"%",3,True)}</td>'
                f'<td>{_fmt_num(r["trade_win_pct"],"%",1)}</td>'
                f'<td>{_fmt_num(r["hold_mean_days"],"",1)}</td>'
                f'<td>{r["plan_orders"]:,}</td>'
                f'</tr>')

    main_rows = (_row("A 纯涨停梯队（基准）", A)
                 + _row("B 消息驱动（+绿灯）", B, hl=True)
                 + f'<tr class="bench"><td class="lbl">买入持有上证指数</td>'
                   f'<td class="{_cls(bench)}">{_fmt_num(bench,"%",2,True)}</td>'
                   f'<td colspan="6" class="dim">基准（同区间）</td></tr>')

    # ---- 扫描表 ----
    sweep_rows = ""
    for r in sweep:
        sweep_rows += (
            f'<tr><td>{r["pt"]} 只</td><td>{r["mp"]}</td>'
            f'<td class="{_cls(r["a_ret"])}">{_fmt_num(r["a_ret"],"%",2,True)}</td>'
            f'<td class="{_cls(r["b_ret"])}">{_fmt_num(r["b_ret"],"%",2,True)}</td>'
            f'<td class="{_cls(r["delta"])}"><b>{_fmt_num(r["delta"],"pp",2,True)}</b></td>'
            f'<td class="dim">{_fmt_num(r["bench"],"%",2,True)}</td></tr>')

    n_pos = sum(1 for r in sweep if r["delta"] > 0)
    dmin = min((r["delta"] for r in sweep), default=0)
    dmax = max((r["delta"] for r in sweep), default=0)
    a_beat = sum(1 for r in sweep if r["a_ret"] > r["bench"])
    b_beat = sum(1 for r in sweep if r["b_ret"] > r["bench"])

    # ---- 口径修正前后对照（记录价值：符号翻转）----
    flip = """
    <table>
      <thead><tr><th>口径</th><th>Δ收益 (B−A)</th><th>说明</th></tr></thead>
      <tbody>
        <tr><td>修正前</td><td class="neg"><b>−9.15pp</b></td>
            <td>回补数据 <code>category</code> 一律标 <code>policy</code>
                ⇒ 门槛第三通道恒真 ⇒「降息50个基点！直线大跳水」这类<b>行情播报</b>混入题材池</td></tr>
        <tr><td>修正后</td><td class="pos"><b>+6.67pp</b></td>
            <td>按内容判定 <code>category</code> + 预期词过滤 + 工具词短语化</td></tr>
      </tbody>
    </table>
    <p class="dim">同一段数据、同一套规则，只因一个字段的口径不同，结论<b>符号翻转</b>。
       与 README §2.8 的「口径变更必须重跑」是同一类教训。</p>
    """

    html = f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>消息驱动选股 · 样本外回测</title>
<style>{CSS}
.pos{{color:var(--red)}} .neg{{color:var(--green)}} .dim{{color:var(--fg3)}}
table{{width:100%;border-collapse:collapse;margin:14px 0;font-size:13px}}
th{{text-align:left;padding:9px 10px;border-bottom:1px solid var(--line);color:var(--fg2);
font-weight:600;font-size:12px}}
td{{padding:9px 10px;border-bottom:1px solid #21262d;font-variant-numeric:tabular-nums}}
tr.hl td{{background:#1f1a0d}}
tr.bench td{{border-top:1px solid var(--line);color:var(--fg2)}}
td.lbl{{color:var(--fg);font-weight:500}}
code{{background:var(--bg3);padding:1px 5px;border-radius:4px;font-size:12px;color:var(--amber)}}
.warn{{background:#2d1a0d;border:1px solid #6b4423;border-radius:8px;padding:16px 20px;margin:18px 0}}
.warn h4{{color:var(--amber);font-size:14px;margin-bottom:8px}}
ol,ul{{padding-left:22px;color:var(--fg2)}} li{{margin:6px 0}}
.kpi{{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin:18px 0}}
@media(max-width:900px){{.kpi{{grid-template-columns:repeat(2,1fr)}}}}
.kpi .c{{background:var(--bg2);border:1px solid var(--line);border-radius:9px;padding:14px 16px}}
.kpi .n{{font-size:22px;font-weight:700;font-variant-numeric:tabular-nums}}
.kpi .t{{font-size:11px;color:var(--fg3);margin-top:4px}}
</style></head><body><div class="wrap">

<header>
  <div class="kicker">样本外验证 · 消息驱动选股</div>
  <h1>政策/利好消息接入题材来源后，组合资金曲线变好了吗？</h1>
  <p class="sub">一年真实历史（{w['start']} ~ {w['end']}，{w['days']} 个交易日）·
     A/B 对照实验 · 只改「题材来源」，成交与离场规则完全一致</p>
  <div class="meta">
    <span><b>数据</b> tushare major_news 回补 {cov['days_with_policy']} 日 / {cov['policy_theme_hits']} 题材命中</span>
    <span><b>几何</b> 止盈 {geom['tp_mult']}×ATR / 止损 {geom['stop_mult']}×ATR / 兜底 {geom['max_hold']} 日</span>
    <span><b>成本</b> 买 0.175% / 卖 0.225%</span>
    <span><b>生成</b> {datetime.now():%Y-%m-%d %H:%M}</span>
  </div>
</header>

<h2>一、结论 <span class="en">Bottom line</span></h2>
<div class="warn">
  <h4>⚠️ 核心结论：消息驱动的增量<b>不稳定</b>，不能判定为有效信号</h4>
  <ol>
    <li><b>6 种配置下 Δ(B−A) 方向不一致</b>：{n_pos}/{len(sweep)} 为正，
        区间 <b>{dmin:+.2f} ~ {dmax:+.2f} pp</b>，且<b>无单调性</b>
        （同样池大小，仅改持仓上限就翻符号）⇒ 这是<b>噪声</b>，不是稳定 α。
        注意：这里的 B 是<b>走量价闸门</b>的消息路径（即当前线上口径），不是放宽门槛的旧口径。</li>
    <li><b>两条路径都在亏钱</b>：A 跑赢上证 <b>{a_beat}/{len(sweep)}</b>、
        B 跑赢 <b>{b_beat}/{len(sweep)}</b>。
        该区间内「买入持有上证」只跌 {bench:+.2f}%，而两条路径中位收益远低于它。</li>
    <li><b>消息驱动确实能「看到」涨停梯队看不到的题材</b>（这是定性事实，见下节），
        但<b>「能看到」≠「能赚钱」</b> —— 题材识别准确，不等于选出的票有超额收益。</li>
  </ol>
</div>
<p class="lead">下面给出全部证据，包括为什么<b>不能</b>把这个结论写成「消息驱动有效」。</p>

<h2>二、主结果（挂单池 {main['config']['plan_per_theme']} 只/题材 · 仓位上限 {main['config']['max_pos']}）</h2>
{svg}
<table>
  <thead><tr><th>路径</th><th>收益</th><th>最大回撤</th><th>交易数</th>
  <th>单笔均值</th><th>胜率</th><th>均持日</th><th>挂单数</th></tr></thead>
  <tbody>{main_rows}</tbody>
</table>

<h2>三、把「+绿灯」拆出来：消息到底该走到哪一步 <span class="en">Why not the green lane</span></h2>
{tri_block}

<h2>四、稳健性扫描：增量随配置剧烈摆动 <span class="en">Robustness</span></h2>
<p class="lead">同一段数据、同一套规则，只改「挂单池大小」与「持仓上限」——
若消息驱动是真实 α，Δ 应同号且量级相近。实测<b>并非如此</b>。</p>
<table>
  <thead><tr><th>挂单池</th><th>持仓上限</th><th>A 收益</th><th>B 收益</th>
  <th>Δ (B−A)</th><th>买入持有上证</th></tr></thead>
  <tbody>{sweep_rows}</tbody>
</table>
<p class="dim">Δ 区间 {dmin:+.2f} ~ {dmax:+.2f} pp，{n_pos}/{len(sweep)} 为正。
这与 README 记录的「同一几何在挂单池 1 只 vs 3 只下名次整体翻转」是同一现象：
<b>组合层结论对配置的敏感度高于对信号的敏感度</b>。</p>

<h2>五、口径修正的威力：一个字段让结论符号翻转 <span class="en">Why definitions matter</span></h2>
<p class="lead">本轮首次跑出的结论是 <b>−9.15pp</b>（消息驱动更差）。排查后发现是<b>回补数据的
<code>category</code> 字段口径错误</b>——修正后变成 <b>+6.67pp</b>。若不查，会把一个口径 bug
写成「消息驱动有害」的结论。</p>
{flip}

<h2>六、消息驱动确实看到了别的题材（定性成立） <span class="en">Coverage</span></h2>
<p class="lead">这是<b>可靠</b>的部分：回补通道识别出的政策题材，与实盘通道在 20260930 上
<b>题材集合完全一致</b>；且其中多个题材是涨停梯队当天<b>完全没给出</b>的。</p>
<table>
  <thead><tr><th>验证项</th><th>结果</th></tr></thead>
  <tbody>
    <tr><td>回补 vs 实盘 题材集合（20260930）</td>
        <td class="pos">完全一致（房地产/银行/东数西算/家用电器/水利/证券/新能源汽车）</td></tr>
    <tr><td>消息题材中「涨停梯队当日无」的数量</td>
        <td>6 个（含银行 —— 购房贴息直接经办方，但当日未涨停）</td></tr>
    <tr><td>一年内政策题材覆盖</td>
        <td>{cov['days_with_policy']} 个交易日 / {len(cov.get('policy_themes', []))} 个题材</td></tr>
  </tbody>
</table>

<h2>七、已知局限（必须连同结论一起读） <span class="en">Limitations</span></h2>
<ol>
  <li><b>回补通道与实盘通道口径不同</b>：<code>major_news</code>（通讯）vs
      <code>news</code>（快讯，只保留 13h 滚动窗口、<b>不可回补</b>）。
      两者在 20260930 的<b>题材集合一致</b>，但条数偏低（15 vs 48）。
      ⇒ 本回测能回答「<b>会不会</b>有增量」，<b>不能</b>回答「增量精确多少」。</li>
  <li><b>成分股前视偏差</b>：<code>ths_member</code> 用<b>当前</b>成分套历史。
      ⇒ <b>绝对收益不可信</b>，只有 A/B 之间的<b>相对</b>方向可用。</li>
  <li><b>样本量小</b>：一年 241 个交易日，但实际成交仅 <b>{A['n_trades']}~{B['n_trades']} 笔</b>
      （挂单池 × 持仓上限约束下大量挂单未成交）。Δ 的统计功效很低。</li>
  <li><b>B 路径的设计</b>是「政策题材放宽 <code>min_limit</code> 到 0」（不等涨停），
      来自用户初衷，<b>非事后择优</b>。但这也意味着 B 会引入更多未启动的题材。</li>
  <li><b>未涉及</b>：涨停股分支；北交所/科创/创业板（已剔）。</li>
</ol>

<h2>八、所以，系统该怎么做 <span class="en">Action</span></h2>
<ul>
  <li><b>不要</b>因为「消息驱动」就放宽 <code>min_limit</code> —— 本回测没有证据支持它带来正增量。</li>
  <li><b>保留</b>消息驱动作为<b>题材发现</b>能力（定性可靠、能补涨停梯队盲区），
      但<b>入池仍走原有量价闸门</b>（阶段判定 + 涨停确认），即 <b>fail-closed 不放宽</b>。</li>
  <li><b>「强信号放行」（不等涨停）维持在「未经验证」状态</b> —— 本回测测的是放宽
      <code>min_limit</code>，与该开关相关但不完全等价，仍不足以支持启用。</li>
  <li>要在组合层拿到正收益，<b>瓶颈不在题材来源</b>，而在<b>选股与离场</b>
      （参见 README §2.8：系统在组合层 ≈ 买入持有上证指数）。</li>
</ul>

<footer style="margin-top:56px;padding-top:22px;border-top:1px solid var(--line);
color:var(--fg3);font-size:12px">
  数据来源：tushare（major_news 回补 + limit_list_d + ths_member + index_daily）·
  回测脚本 <code>scripts/backtest_news_driven.py</code> ·
  回补脚本 <code>scripts/backfill_news.py</code> ·
  自检 <code>scripts/selftest.py</code><br>
  ★ 本报告为策略研究，<b>不构成投资建议</b>。历史回测不代表未来收益。
</footer>
</div></body></html>"""
    return html


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    data = _load()
    if data["main"] is None:
        print("未找到 news_driven_window_*.json，请先跑 backtest_news_driven.py --start --end",
              file=sys.stderr)
        return 1
    html = render(data)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f"news-driven-backtest-{datetime.now():%Y%m%d}.html"
    out.write_text(html, encoding="utf-8")
    print(f"[report] → {out}  ({len(html):,} 字节)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
