#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""P1 验证报告：线上 `low_absorb` 完整规则回测。

回答一个此前的**未验证假设**：
  「线上主推路径（scripts/low_absorb.py 的 7 条规则）真的能赚钱吗？」

做法：把线上 7 条规则在 `backtest_ab_tx.py` 内**逐条等价实现**，与旧 3 条口径
在同一批数据、同一套可交易性口径下并列比较。

产出：reports/p1-low-absorb-<date>.html
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config.settings import DATA_DIR  # noqa: E402

RESULT = DATA_DIR / "backtest" / "ab_tx_20240101_20260929.json"
BASE = DATA_DIR / "backtest" / "ab_tx_20240101_20260929.pre-p1.bak.json"
OUT_DIR = ROOT / "reports"

CSS = """
:root{
  --bg:#0d1117;--bg2:#161b22;--bg3:#1c2128;--line:#30363d;
  --fg:#e6edf3;--fg2:#8b949e;--fg3:#6e7681;
  --red:#f85149;--green:#3fb950;--amber:#d29922;--blue:#58a6ff;
  --purple:#bc8cff;--cyan:#39c5cf;
}
*{box-sizing:border-box;margin:0;padding:0}
body{background:var(--bg);color:var(--fg);font-family:-apple-system,"Segoe UI","Microsoft YaHei",sans-serif;
  font-size:14px;line-height:1.75;-webkit-font-smoothing:antialiased}
.wrap{max-width:1180px;margin:0 auto;padding:40px 28px 80px}
header{border-bottom:1px solid var(--line);padding-bottom:26px;margin-bottom:34px}
.kicker{font-size:12px;letter-spacing:.18em;color:var(--blue);text-transform:uppercase;margin-bottom:10px;font-weight:600}
h1{font-size:29px;font-weight:700;letter-spacing:-.5px;margin-bottom:12px}
.sub{color:var(--fg2)}
.meta{margin-top:16px;display:flex;gap:20px;flex-wrap:wrap;font-size:12px;color:var(--fg3)}
.meta b{color:var(--fg2);font-weight:500}
h2{font-size:19px;font-weight:650;margin:48px 0 8px;padding-left:12px;border-left:3px solid var(--blue)}
h2 .en{font-size:12px;color:var(--fg3);font-weight:400;margin-left:10px}
.lead{color:var(--fg2);margin:10px 0 20px;padding-left:15px}
h3{font-size:15px;font-weight:600;margin:26px 0 12px}
.grid{display:grid;gap:14px}
.g3{grid-template-columns:repeat(3,1fr)}
.g2{grid-template-columns:repeat(2,1fr)}
.g4{grid-template-columns:repeat(4,1fr)}
@media(max-width:900px){.g3,.g2,.g4{grid-template-columns:1fr}}
.card{background:var(--bg2);border:1px solid var(--line);border-radius:10px;padding:18px 20px}
.card .k{font-size:11px;color:var(--fg3);letter-spacing:.1em;margin-bottom:8px}
.card .v{font-size:25px;font-weight:700;font-family:"SF Mono",Consolas,monospace;letter-spacing:-1px}
.card .d{font-size:12px;color:var(--fg2);margin-top:6px;line-height:1.6}
table{width:100%;border-collapse:collapse;margin:16px 0;font-size:13px}
th{background:var(--bg3);color:var(--fg2);font-weight:600;text-align:left;padding:10px 12px;
  border-bottom:1px solid var(--line);font-size:12px;white-space:nowrap}
td{padding:10px 12px;border-bottom:1px solid #21262d;vertical-align:top}
tr:last-child td{border-bottom:none}
tbody tr:hover{background:#161b22}
.mono{font-family:"SF Mono",Consolas,monospace;font-size:12px}
.num{text-align:right;font-family:"SF Mono",Consolas,monospace}
.pill{display:inline-block;padding:2px 9px;border-radius:20px;font-size:11px;font-weight:600;white-space:nowrap}
.p-ok{background:rgba(63,185,80,.15);color:var(--green);border:1px solid rgba(63,185,80,.35)}
.p-bad{background:rgba(248,81,73,.15);color:var(--red);border:1px solid rgba(248,81,73,.35)}
.p-warn{background:rgba(210,153,34,.15);color:var(--amber);border:1px solid rgba(210,153,34,.35)}
.p-info{background:rgba(88,166,255,.15);color:var(--blue);border:1px solid rgba(88,166,255,.35)}
.p-mute{background:rgba(110,118,129,.15);color:var(--fg2);border:1px solid var(--line)}
.p-purple{background:rgba(188,140,255,.15);color:var(--purple);border:1px solid rgba(188,140,255,.35)}
.note{background:var(--bg2);border:1px solid var(--line);border-left:3px solid var(--blue);
  border-radius:8px;padding:14px 18px;margin:18px 0;color:var(--fg2);font-size:13px}
.note.hot{border-left-color:var(--red)}
.note.good{border-left-color:var(--green)}
.note.warnc{border-left-color:var(--amber)}
.note.purple{border-left-color:var(--purple)}
.note b{color:var(--fg)}
.note .t{display:block;color:var(--fg);font-weight:600;margin-bottom:6px}
code{background:var(--bg3);padding:2px 6px;border-radius:4px;font-family:"SF Mono",Consolas,monospace;
  font-size:12px;color:var(--cyan);border:1px solid var(--line)}
footer{margin-top:60px;padding-top:20px;border-top:1px solid var(--line);
  color:var(--fg3);font-size:12px;display:flex;justify-content:space-between;flex-wrap:wrap;gap:10px}
.hl-red{color:var(--red);font-weight:600}
.hl-green{color:var(--green);font-weight:600}
.hl-amber{color:var(--amber);font-weight:600}
.hl-blue{color:var(--blue);font-weight:600}
.hl-purple{color:var(--purple);font-weight:600}
.bar{height:8px;border-radius:4px;background:var(--bg3);overflow:hidden;min-width:60px}
.bar>i{display:block;height:100%;background:var(--blue)}
.bar.red>i{background:var(--red)}
.bar.green>i{background:var(--green)}
"""

BIAS = "本报告是研究结论，不是投资建议。所有收益率为历史统计，不构成任何未来收益承诺。"


def _fmt(v, nd=3):
    return "—" if v is None else f"{v:.{nd}f}"


def _mean_cell(v):
    """均值染色：中国习惯 —— 正红负绿。"""
    if v is None:
        return '<td class="num">—</td>'
    cls = "hl-red" if v > 0 else ("hl-green" if v < 0 else "")
    return f'<td class="num {cls}">{v:+.3f}%</td>'


def _t_cell(t):
    if t is None:
        return '<td class="num">—</td>'
    if abs(t) >= 3:
        cls = "hl-purple"
    elif abs(t) >= 2:
        cls = "hl-amber"
    else:
        cls = "p-mute"
    return f'<td class="num"><span class="{cls}">{t:+.2f}</span></td>'


def _caliber_table(new, key, title, desc):
    d = new[key]
    rows = []
    for g in d["groups"]:
        rows.append(
            "<tr>"
            f'<td class="mono">{g["group"]}</td>'
            f'<td class="num">{g.get("n", 0):,}</td>'
            f'{_mean_cell(g.get("mean"))}'
            f'<td class="num">{_fmt(g.get("win_rate"), 1)}%</td>'
            f'<td class="num">{_fmt(g.get("median"))}%</td>'
            f'<td class="num">{_fmt(g.get("p90"))}%</td>'
            f'{_t_cell(g.get("t_stat"))}'
            "</tr>"
        )
    wt_parts = []
    for k, v in d.items():
        if not k.startswith("welch_t_"):
            continue
        cls = "hl-purple" if abs(v) >= 3 else ("hl-amber" if abs(v) >= 2 else "")
        name = k.replace("welch_t_", "").replace("_vs_", " vs ")
        wt_parts.append(
            '<div style="display:flex;justify-content:space-between;padding:5px 0;'
            'border-bottom:1px dashed #21262d;font-size:12px">'
            f'<span style="color:var(--fg2)">{name}</span>'
            f'<span class="mono {cls}">{v:+.2f}</span>'
            "</div>"
        )
    wt = "".join(wt_parts)
    return f"""
<h3>{title}</h3>
<p style="color:var(--fg2);font-size:13px;margin-bottom:6px">{desc}</p>
<table>
  <thead><tr><th>分组</th><th class="num">样本 n</th><th class="num">均值</th>
  <th class="num">胜率</th><th class="num">中位数</th><th class="num">p90</th><th class="num">t 值</th></tr></thead>
  <tbody>{''.join(rows)}</tbody>
</table>
<div class="card" style="padding:14px 18px"><div class="k">WELCH T（组间差异）</div>{wt}</div>
"""


def render(new: dict, base: dict) -> str:
    w = new["window"]
    st = {g["group"]: g for g in new["strict"]["groups"]}
    cs = {g["group"]: g for g in new["cons"]["groups"]}
    a, b = st["A_追涨停"], st["B_低吸放量_3条"]
    b2, b2t = st["B2_线上low_absorb_7条"], st["B2T_线上打分Top"]
    c = st["C_板块等权基准"]
    t_a_b2 = new["strict"]["welch_t_A_vs_B2"]
    t_b_b2 = new["strict"]["welch_t_B_vs_B2"]
    t_b_b2t = new["strict"]["welch_t_B_vs_B2T"]
    rg = new["by_regime_strict"]

    # ---- 漏斗 ----
    f = new["low_absorb_funnel"]
    tot = f["blocked_total"] + f["passed"]
    rule_label = {
        "amount": "成交额 < 2 亿（线上额外条件）",
        "pct_range": "涨幅不在 −1% ~ +7%",
        "vol_ratio": "未放量（< 5 日均额 1.2 倍）",
        "circ_mv": "流通市值 < 30 亿",
        "turnover": "换手不在 2% ~ 15%",
        "dist_ma20": "距 MA20 < −3%（趋势已破）",
        "hist_short": "日线不足 21 根",
        "no_row": "当日无行情",
    }
    funnel_rows = "".join(
        "<tr>"
        f'<td>{rule_label.get(k, k)}</td>'
        f'<td class="num">{v:,}</td>'
        f'<td class="num">{100 * v / tot:.2f}%</td>'
        f'<td><div class="bar red"><i style="width:{min(100, 100 * v / tot * 2.5):.1f}%"></i></div></td>'
        "</tr>"
        for k, v in f["blocked_by_rule"].items()
    )
    funnel_rows += (
        "<tr style='background:#161b22'>"
        f'<td><b>通过全部规则</b></td><td class="num"><b>{f["passed"]:,}</b></td>'
        f'<td class="num"><b>{f["pass_rate_pct"]}%</b></td>'
        f'<td><div class="bar green"><i style="width:{min(100, f["pass_rate_pct"] * 2.5):.1f}%"></i></div></td></tr>'
    )

    # ---- 环境分层 ----
    reg_label = {"up": "上行", "down": "下行", "range": "震荡", "unknown": "未分类（MA20 预热期）"}
    reg_rows = "".join(
        "<tr>"
        f'<td>{reg_label.get(k, k)}</td>'
        f'<td class="num">{v["A"].get("n", 0):,}</td>'
        f'{_mean_cell(v["A"].get("mean"))}'
        f'<td class="num">{v["B"].get("n", 0):,}</td>'
        f'{_mean_cell(v["B"].get("mean"))}'
        f'<td class="num">{v["B2"].get("n", 0):,}</td>'
        f'{_mean_cell(v["B2"].get("mean"))}'
        f'{_mean_cell(v["B2T"].get("mean"))}'
        f'{_t_cell(v.get("welch_t_A_vs_B2"))}'
        "</tr>"
        for k, v in new["by_regime_strict"].items()
    )

    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>P1 验证 · 线上 low_absorb 完整规则回测</title>
<style>{CSS}</style></head>
<body><div class="wrap">

<header>
  <div class="kicker">QUANT-DRAGON · P1 验证报告</div>
  <h1>线上 <code>low_absorb</code> 完整规则回测验证</h1>
  <div class="sub">把「主推路径」从<b>未验证假设</b>变成<b>有证据的结论</b> —— 结果一半是好消息，一半是坏消息。</div>
  <div class="meta">
    <span><b>窗口</b> {w["start"]} → {w["end"]}（{w["hold_days"]} 日持有）</span>
    <span><b>样本</b> {w["themes_effective"]} 个板块 / {w["signal_days"]} 个启动日</span>
    <span><b>主口径</b> strict（一字跌停顺延 + 剔除买不进）</span>
    <span><b>生成</b> {new.get("generated_at", "")}</span>
  </div>
</header>

<h2>一、一句话结论 <span class="en">verdict</span></h2>
<div class="grid g4">
  <div class="card"><div class="k">结论 ① 主推路径有效</div>
    <div class="v hl-green">t = {t_a_b2:+.2f}</div>
    <div class="d">线上口径 vs 追涨停，极端显著。<b>「主推路径是未验证假设」这条局限可以关闭。</b></div></div>
  <div class="card"><div class="k">结论 ② 7 条 &gt; 3 条？</div>
    <div class="v hl-amber">t = {t_b_b2:+.2f}</div>
    <div class="d">不显著。多出的 4 条约束<b>没有带来收益增量</b>，却砍掉 {100 * (1 - b2.get("n", 0) / max(1, b.get("n", 1))):.0f}% 的样本。</div></div>
  <div class="card"><div class="k">结论 ③ 打分排序有效？</div>
    <div class="v hl-amber">t = {t_b_b2t:+.2f}</div>
    <div class="d">不显著。线上打分函数对 5 日收益<b>几乎没有区分度</b>。</div></div>
  <div class="card"><div class="k">结论 ④ 扣成本后</div>
    <div class="v hl-red">{cs["B2_线上low_absorb_7条"].get("mean", 0):+.3f}%</div>
    <div class="d">保守口径（扣 0.3% 滑点）下期望收益<b>落在成本线附近</b>，不能当作 alpha 依赖。</div></div>
</div>

<div class="note good"><span class="t">✅ 好消息：主推路径比「追涨停」强得多，且不是运气</span>
strict 口径（一字跌停顺延到下一可卖日、剔除一字涨停买不进的样本）下：
追涨停 <span class="hl-green">{a.get("mean", 0):+.3f}%</span>、胜率 {a.get("win_rate")}%、
n={a.get("n", 0):,}；线上 low_absorb <span class="hl-red">{b2.get("mean", 0):+.3f}%</span>、
胜率 {b2.get("win_rate")}%、n={b2.get("n", 0):,}。
组间 Welch t = <b>{t_a_b2:+.2f}</b>，|t| 远大于 3，<b>在摩擦与可交易性约束下依然成立</b>。
</div>

<div class="note warnc"><span class="t">⚠️ 坏消息：多出来的 4 条规则和打分函数都是「死重」</span>
线上 <code>low_absorb.py</code> 比回测 B 组多四条约束（成交额≥5日均额1.2倍 / 换手2~15% /
流通≥30亿 / 距MA20≥−3%）。把它们加进去后：
B 均值 {b.get("mean", 0):+.3f}% → B2 <b>{b2.get("mean", 0):+.3f}%</b>（<span class="hl-green">略降</span>），
Welch t = <b>{t_b_b2:+.2f}</b>（<span class="hl-amber">不显著</span>）。
按分数排序取 Top 同样无增量（t = {t_b_b2t:+.2f}）。
<b>即：四条约束与打分函数筛掉了一部分样本，却没有筛出更高的收益。</b>
</div>

<h2>二、五分组 × 四档口径 <span class="en">main table</span></h2>
<div class="lead">四档口径从宽到严：理想（可买必买） → 可执行（剔买不进） → 严格（卖不掉则顺延） → 保守（再扣 0.3% 滑点）。
<b>只看 strict / cons 两档</b>，理想口径只是上界。</div>
{_caliber_table(new, "strict", "主口径：strict（★ 结论以此为准）", "一字跌停顺延到下一个可卖交易日；剔除 T+1 一字涨停买不进的样本；剔除流动性不足。")}
{_caliber_table(new, "cons", "保守口径：cons（strict + 双边滑点 0.3%）", "在 strict 基础上扣除固定滑点与冲击成本估计。这是最接近真实散户执行的档位。")}
{_caliber_table(new, "exec", "可执行口径：exec（旧，卖不掉直接剔除）", "偏乐观 —— 一字跌停卖不掉时直接剔除该笔，等于假装没买过。保留供对照。")}
{_caliber_table(new, "ideal", "理想口径：ideal（上界，不可实现）", "只要有价就假设能成交。仅作理论上界参考，不用于决策。")}

<h2>三、规则漏斗 <span class="en">funnel</span></h2>
<div class="lead">从「启动日 × 板块成分股」的 <b>{tot:,}</b> 个候选出发，逐条规则过筛，最终 <b>{f["passed"]:,}</b> 个通过（{f["pass_rate_pct"]}%）。
可以看到<b>成本最大的两条是「成交额 &lt; 2 亿」和「涨幅不在 −1~7%」</b>—— 前者是线上比旧口径多出来的硬门槛。</div>
<table>
  <thead><tr><th>拦截规则</th><th class="num">拦截数</th><th class="num">占比</th><th>分布</th></tr></thead>
  <tbody>{funnel_rows}</tbody>
</table>
<div class="note"><span class="t">读法</span>
「拦截数」是<b>规则与现实的差异数</b>，不是「发现的问题数」。
例如 <code>amount</code> 拦下 27.1 万个候选，含义是「绝大多数板块成分股当日成交额不到 2 亿」，
这是 A 股小票的常态，而非异常。
</div>

<h2>四、市场环境分层 <span class="en">regime split</span></h2>
<div class="lead">按上证 MA20 位置与斜率划分。B2 在所有环境都优于 A，但<b>各环境内部 B 与 B2 的相对优劣会翻转</b>。</div>
<table>
  <thead><tr>
    <th>环境</th><th class="num">A n</th><th class="num">A 均值</th>
    <th class="num">B n</th><th class="num">B 均值</th>
    <th class="num">B2 n</th><th class="num">B2 均值</th>
    <th class="num">B2T 均值</th><th class="num">t(A vs B2)</th>
  </tr></thead>
  <tbody>{reg_rows}</tbody>
</table>
<div class="note warnc"><span class="t">★ 一个反直觉的细节</span>
<b>下行市</b>里 B（{rg["down"]["B"].get("mean", 0):+.3f}%）明显好于 B2（{rg["down"]["B2"].get("mean", 0):+.3f}%）；
<b>上行市</b>里 B2（{rg["up"]["B2"].get("mean", 0):+.3f}%）略好于 B（{rg["up"]["B"].get("mean", 0):+.3f}%）。
含义：线上多出的四条约束在<b>上涨环境里起过滤作用</b>，在下跌环境里则<b>误杀了原本能扛住的票</b>。
「未分类」桶是上证 MA20 预热期的前 25 个交易日（集中在 2024-01~02 急跌段），n 极小，<b>做统计时须剔除</b>。
</div>

<h2>五、方法论与已知局限 <span class="en">limitations</span></h2>
<div class="note hot"><span class="t">口径等价性</span>
B2/B2T 是本文件内<b>按 <code>low_absorb.py</code> 逐条改写</b>的等价实现（阈值全部抽成模块常量，
并有 <code>scripts/selftest.py</code> 的单元测试锁死）。但两者仍有一处差异：
线上 <code>low_absorb</code> 的候选池来自「处于启动期/发酵期的题材」，而本回测用
「板块当日 ≥3 只涨停」作为启动日的代理口径 —— 与 A/B 组完全一致，故三者可比。
</div>
<ul style="color:var(--fg2);font-size:13px;padding-left:22px">
  <li><b>成分股前视偏差</b>：回测用 <code>ths_member</code> 的<b>当前</b>成分套到 2024 年历史，属系统性乐观偏差（未修正，见 README 已知局限）。</li>
  <li><b>不复权价格</b>：用不复权收盘价计算相对收益，分红送转未剔除。</li>
  <li><b>一字板近似</b>：用 <code>|open−high|/open ≤ 0.5%</code> 近似判定一字板，未使用逐笔封单数据。</li>
  <li><b>滑点为常数</b>：统一 0.3%，未按个股流动性分档。</li>
  <li><b>样本量差异</b>：B2 的 n 比 B 少 {b.get("n", 0) - b2.get("n", 0):,}，比较结论时已用 Welch t（不假设等方差）而非朴素均值差。</li>
  <li><b>无组合层</b> ✅ <b>已于 2026-09-30 补齐</b>：本回测是「逐笔独立」统计，
    不代表资金账户收益。组合层仿真见 <code>reports/portfolio-20260930.html</code> ——
    72 个配置里仅 3 个（4.2%）跑赢买入持有上证，中位亏 39.3%。
    <b>逐笔的 +0.357% 在复利里消失了</b>（算术→几何的 σ²/2 拖累）。
    看本报告结论时请务必对照那份报告。</li>
</ul>

<h2>六、行动建议 <span class="en">actions</span></h2>
<table>
  <thead><tr><th>优先级</th><th>动作</th><th>理由</th></tr></thead>
  <tbody>
    <tr><td><span class="pill p-ok">保留</span></td>
      <td>继续用 <code>low_absorb</code> 作为主推路径</td>
      <td>strict 口径 t={t_a_b2:+.2f}，相对追涨停的优势经得起摩擦检验。</td></tr>
    <tr><td><span class="pill p-ok">否掉</span></td>
      <td>把 4 条增量约束从「硬门槛」降为「打分项」 —— <b>❌ 被数据否掉，不执行</b></td>
      <td>本报告只看到 t={t_b_b2:+.2f} 不显著，据此建议降级。组合层回测
        （<code>reports/portfolio-20260930.html</code>）把它实现为候选源 <b>B3</b> 后实测：
        B3 最优 −2.6% <b>低于</b> B2 的 +1.8%，候选池从 6.3 万撑到 23.2 万。
        <b>降级只是把劣质候选放进池子，而打分本身是负增量的。硬门槛保持原样。</b></td></tr>
    <tr><td><span class="pill p-ok">已落实</span></td>
      <td>废弃当前打分函数的「排序取 Top」用法 —— ✅ 2026-09-30 已上线</td>
      <td>本报告看到 t={t_b_b2t:+.2f}（无区分度）；组合层进一步在<b>全局 Top-N 尺度</b>上
        证实是<b>显著负增量</b>（3 源 × 3 个 N 全为负且随集中度单调恶化）。
        已改为 <code>quant/screen/sampling.stable_sample</code> 确定性抽样取票
        （与已验证的 B2 组同口径），<code>score</code> 降为解释标签。</td></tr>
    <tr><td><span class="pill p-ok">已完成</span></td>
      <td>补组合层风控（敞口上限 + 资金曲线 + 最大回撤）—— ✅ 2026-09-30 已完成</td>
      <td>结果见 <code>reports/portfolio-20260930.html</code>：72 个配置里仅 3 个（4.2%）
        跑赢买入持有上证（+29.31%），中位亏 39.3%。<b>当前形态不应投入真金。</b></td></tr>
    <tr><td><span class="pill p-info">再验证</span></td>
      <td>用「上行/下行」环境开关控制仓位</td>
      <td>分层显示 B2 在上行市 +0.277%、下行市 +0.850%，环境对绝对收益的影响大于规则本身。</td></tr>
  </tbody>
</table>

<footer>
  <span>{BIAS}</span>
  <span class="mono">回测结果：data/backtest/ab_tx_20240101_20260929.json</span>
</footer>
</div></body></html>"""


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    if not RESULT.exists():
        print(f"[p1] 缺少回测结果 {RESULT}", file=sys.stderr)
        return 1
    new = json.loads(RESULT.read_text(encoding="utf-8"))
    base = json.loads(BASE.read_text(encoding="utf-8")) if BASE.exists() else {}
    if "B2_线上low_absorb_7条" not in {g["group"] for g in new["strict"]["groups"]}:
        print("[p1] 结果文件不含 B2 分组，请先运行 scripts/backtest_ab_tx.py", file=sys.stderr)
        return 1
    html = render(new, base)
    date = datetime.now().strftime("%Y%m%d")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f"p1-low-absorb-{date}.html"
    out.write_text(html, encoding="utf-8")

    # 交付前自检：剥掉 <style> 后不应残留未解析占位符，且关键结论须在文中
    body = html.split("</style>", 1)[-1]
    assert "{" + "{" not in body and "}" + "}" not in body, "存在未解析占位符"
    for kw in ("B2_线上low_absorb_7条", "规则漏斗", "行动建议", "已知局限"):
        assert kw in html, f"报告缺少关键内容：{kw}"
    print(f"[p1] → {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
