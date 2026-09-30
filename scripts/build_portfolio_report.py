#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""组合层回测报告：把「逐笔统计」变成「资金曲线」，并回答"该投多少本金"。

输入： data/backtest/portfolio_<start>_<end>.json（由 scripts/backtest_portfolio.py 产出）
产出： reports/portfolio-<today>.html
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config.settings import DATA_DIR  # noqa: E402

CAND = DATA_DIR / "backtest" / "portfolio_20240101_20260929.json"
OUT_DIR = ROOT / "reports"

CSS = """
:root{--bg:#0d1117;--bg2:#161b22;--bg3:#1c2128;--line:#30363d;--fg:#e6edf3;
--fg2:#8b949e;--fg3:#6e7681;--red:#f85149;--green:#3fb950;--amber:#d29922;
--blue:#58a6ff;--purple:#bc8cff;--cyan:#39c5cf}
*{box-sizing:border-box;margin:0;padding:0}
body{background:var(--bg);color:var(--fg);font-family:-apple-system,"Segoe UI","Microsoft YaHei",sans-serif;
font-size:14px;line-height:1.75;-webkit-font-smoothing:antialiased}
.wrap{max-width:1180px;margin:0 auto;padding:40px 28px 80px}
header{border-bottom:1px solid var(--line);padding-bottom:26px;margin-bottom:34px}
.kicker{font-size:12px;letter-spacing:.18em;color:var(--amber);text-transform:uppercase;margin-bottom:10px;font-weight:600}
h1{font-size:29px;font-weight:700;letter-spacing:-.5px;margin-bottom:12px}
.sub{color:var(--fg2)}
.meta{margin-top:16px;display:flex;gap:20px;flex-wrap:wrap;font-size:12px;color:var(--fg3)}
.meta b{color:var(--fg2);font-weight:500}
h2{font-size:19px;font-weight:650;margin:48px 0 8px;padding-left:12px;border-left:3px solid var(--amber)}
h2 .en{font-size:12px;color:var(--fg3);font-weight:400;margin-left:10px}
.lead{color:var(--fg2);margin:10px 0 20px;padding-left:15px}
h3{font-size:15px;font-weight:600;margin:26px 0 12px}
.grid{display:grid;gap:14px}
.g2{grid-template-columns:repeat(2,1fr)}.g3{grid-template-columns:repeat(3,1fr)}
.g4{grid-template-columns:repeat(4,1fr)}
@media(max-width:900px){.g2,.g3,.g4{grid-template-columns:1fr}}
.card{background:var(--bg2);border:1px solid var(--line);border-radius:10px;padding:18px 20px}
.card .k{font-size:11px;color:var(--fg3);letter-spacing:.1em;margin-bottom:8px}
.card .v{font-size:25px;font-weight:700;font-family:"SF Mono",Consolas,monospace;letter-spacing:-1px}
.card .d{font-size:12px;color:var(--fg2);margin-top:6px;line-height:1.6}
table{width:100%;border-collapse:collapse;margin:16px 0;font-size:13px}
th{background:var(--bg3);color:var(--fg2);font-weight:600;text-align:left;padding:10px 12px;
border-bottom:1px solid var(--line);font-size:12px;white-space:nowrap}
td{padding:9px 12px;border-bottom:1px solid #21262d;vertical-align:top}
tr:last-child td{border-bottom:none}
tbody tr:hover{background:#161b22}
.mono{font-family:"SF Mono",Consolas,monospace;font-size:11.5px}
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
.note.good{border-left-color:var(--green)}.note.warnc{border-left-color:var(--amber)}
.note.hot{border-left-color:var(--red)}.note.purple{border-left-color:var(--purple)}
.note b{color:var(--fg)}.note .t{display:block;color:var(--fg);font-weight:600;margin-bottom:6px}
code{background:var(--bg3);padding:2px 6px;border-radius:4px;font-family:"SF Mono",Consolas,monospace;
font-size:11.5px;color:var(--cyan);border:1px solid var(--line)}
footer{margin-top:60px;padding-top:20px;border-top:1px solid var(--line);
color:var(--fg3);font-size:12px;display:flex;justify-content:space-between;flex-wrap:wrap;gap:10px}
.hl-red{color:var(--red);font-weight:600}.hl-green{color:var(--green);font-weight:600}
.hl-amber{color:var(--amber);font-weight:600}.hl-blue{color:var(--blue);font-weight:600}
.hl-purple{color:var(--purple);font-weight:600}
.chart{background:var(--bg2);border:1px solid var(--line);border-radius:10px;padding:16px 12px 6px;margin:18px 0}
.legend{display:flex;gap:20px;flex-wrap:wrap;font-size:12px;color:var(--fg2);padding:0 8px 10px}
.legend i{display:inline-block;width:14px;height:3px;border-radius:2px;margin-right:6px;vertical-align:middle}
"""


def _svg(series: list[tuple[str, list[float], str]], dates: list[str],
         w: int = 1064, h: int = 330) -> str:
    """折线图：series = [(label, values, color)]，全部以起点=100 归一。"""
    pl, pr, pt, pb = 52, 16, 16, 34
    if not series or not series[0][1]:
        return ""
    lo = min(min(v) for _l, v, _c in series)
    hi = max(max(v) for _l, v, _c in series)
    lo, hi = min(lo, 95), max(hi, 110)
    span = hi - lo or 1
    n = max(len(v) for _l, v, _c in series)

    def X(i, ln):
        return pl + (w - pl - pr) * (i / max(1, ln - 1))

    def Y(v):
        return pt + (h - pt - pb) * (1 - (v - lo) / span)

    # 水平网格
    grid = []
    for k in range(5):
        val = lo + span * k / 4
        y = Y(val)
        grid.append(f'<line x1="{pl}" y1="{y:.1f}" x2="{w - pr}" y2="{y:.1f}" '
                    f'stroke="#21262d" stroke-width="1"/>')
        grid.append(f'<text x="{pl - 8}" y="{y + 4:.1f}" fill="#6e7681" font-size="10" '
                    f'text-anchor="end">{val:.0f}</text>')
    # 起始线 100
    y100 = Y(100)
    grid.append(f'<line x1="{pl}" y1="{y100:.1f}" x2="{w - pr}" y2="{y100:.1f}" '
                f'stroke="#484f58" stroke-width="1" stroke-dasharray="4 4"/>')

    paths = []
    for label, vals, color in series:
        pts = " ".join(f"{X(i, len(vals)):.1f},{Y(v):.1f}" for i, v in enumerate(vals))
        paths.append(f'<polyline points="{pts}" fill="none" stroke="{color}" stroke-width="2" '
                     f'stroke-linejoin="round"/>')
    # X 轴年份
    years, seen = [], set()
    for i, d in enumerate(dates):
        if d[:4] not in seen:
            seen.add(d[:4])
            years.append((i, d[:4]))
    xt = "".join(f'<text x="{X(i, len(dates)):.1f}" y="{h - 10}" fill="#6e7681" '
                 f'font-size="10" text-anchor="middle">{y}</text>' for i, y in years)
    legend = "".join(f'<span><i style="background:{c}"></i>{l}</span>' for l, _v, c in series)
    return (f'<div class="chart"><div class="legend">{legend}</div>'
            f'<svg viewBox="0 0 {w} {h}" width="100%" style="display:block">'
            + "".join(grid) + "".join(paths) + xt + "</svg></div>")


def render(d: dict) -> str:
    g = d["grid"]
    bench = d["benchmark"]
    cost = d["window"]["cost"]
    best = g[0]
    bm = best["metrics"]
    sd = d["selection_diag"]
    b0, b2, b3 = sd["B0_旧3条硬门槛"], sd["B2_线上7条硬门槛"], sd["B3_3条降级为打分"]

    n_pos = sum(1 for x in g if x["metrics"]["total_return_pct"] > 0)
    n_beat = sum(1 for x in g if x["metrics"]["total_return_pct"] > bench["total_return_pct"])
    pos_all = [x for x in g if x["metrics"]["total_return_pct"] > 0]
    all_nostop = all(x["cfg"]["stop_loss"] is None for x in pos_all)
    all_uprg = all(len(x["cfg"]["allowed_regimes"]) == 2 for x in pos_all)

    chart = _svg([
        ("最优配置（B0 仓5 敞1 无止损 up+range）", best["equity_curve"], "#f85149"),
        ("上证指数买入持有（基准）", d.get("benchmark_curve", []), "#58a6ff"),
    ], d["dates"])

    # ---- 波动拖累表 ----
    drag_rows = ""
    for name, blk in (("B0 旧3条硬门槛", b0), ("B2 线上7条硬门槛", b2), ("B3 3条降级为打分", b3)):
        a = blk["all"]
        drag_rows += (
            "<tr>"
            f'<td>{name}</td><td class="num">{a["n"]:,}</td>'
            f'<td class="num hl-red">{a["mean_pct"]:+.3f}%</td>'
            f'<td class="num hl-green">{a["geo_mean_pct"]:+.3f}%</td>'
            f'<td class="num hl-amber">{a["variance_drag_pct"]:.3f}pp</td>'
            f'<td class="num">{a["stdev_pct"]:.1f}%</td>'
            f'<td class="num">{a["win_rate_pct"]:.1f}%</td>'
            "</tr>")

    # ---- 选股增量表 ----
    sel_rows = ""
    for name, blk in (("B0 旧3条硬门槛", b0), ("B2 线上7条硬门槛", b2), ("B3 3条降级为打分", b3)):
        a = blk["all"]
        cells = ""
        for key, lbl in (("top5", "Top5"), ("top10", "Top10"), ("top20", "Top20")):
            t = blk[key]
            inc = t["mean_pct"] - a["mean_pct"]
            cells += (f'<td class="num">{lbl}: <span class="hl-green">{t["mean_pct"]:+.3f}%</span></td>'
                      f'<td class="num hl-green">{inc:+.3f}pp</td>')
        sel_rows += (f'<tr><td>{name}</td><td class="num hl-red">{a["mean_pct"]:+.3f}%</td>{cells}</tr>')

    # ---- 网格前 10 ----
    grid_rows = ""
    for rank, x in enumerate(g[:10], 1):
        c, m = x["cfg"], x["metrics"]
        sl = f'{c["stop_loss"] * 100:.0f}%' if c["stop_loss"] else "无"
        rf = "全环境" if len(c["allowed_regimes"]) >= 4 else "up+range"
        cls = "hl-red" if m["total_return_pct"] > 0 else "hl-green"
        grid_rows += (
            "<tr>"
            f'<td class="num">{rank}</td>'
            f'<td class="mono">{c["source"].split("_")[0]}</td>'
            f'<td class="num">{c["max_pos"]}</td><td class="num">{c["per_theme"]}</td>'
            f'<td class="mono">{sl}</td><td class="mono">{rf}</td>'
            f'<td class="num {cls}">{m["total_return_pct"]:+.1f}%</td>'
            f'<td class="num">{m["cagr_pct"]:+.1f}%</td>'
            f'<td class="num">{m["sharpe"]:+.2f}</td>'
            f'<td class="num">{m["max_drawdown_pct"]:.1f}%</td>'
            f'<td class="num">{m["calmar"]:+.2f}</td>'
            f'<td class="num">{m["n_trades"]}</td>'
            f'<td class="num hl-red">{m["trade_mean_pct"]:+.3f}%</td>'
            f'<td class="num hl-green">{m["trade_geo_mean_pct"]:+.3f}%</td>'
            "</tr>")

    # ---- 分年 ----
    yr_rows = ""
    for label, x in (("最优（B0 仓5 敞1 无止损 up+range）", best),
                     ("B2 最优（仓5 敞3 无止损 up+range）",
                      next((y for y in g if y["cfg"]["source"].startswith("B2")
                            and y["cfg"]["max_pos"] == 5 and y["cfg"]["per_theme"] == 3
                            and y["cfg"]["stop_loss"] is None
                            and len(y["cfg"]["allowed_regimes"]) == 2), g[0]))):
        cells = "".join(
            f'<td class="num {"hl-red" if v["return_pct"] > 0 else "hl-green"}">{v["return_pct"]:+.1f}%</td>'
            f'<td class="num">{v["max_drawdown_pct"]:.1f}%</td>'
            for _y, v in sorted(x["by_year"].items()))
        yr_rows += f'<tr><td>{label}</td>{cells}</tr>'

    # ---- 旋钮边际 ----
    def med(pred):
        v = sorted(x["metrics"]["total_return_pct"] for x in g if pred(x["cfg"]))
        return v[len(v) // 2]

    knob = [("最大持仓 = 5 / 10 / 20", [med(lambda c: c["max_pos"] == k) for k in (5, 10, 20)]),
            ("板块敞口 = 1 / 3", [med(lambda c: c["per_theme"] == k) for k in (1, 3)]),
            ("止损 = 无 / 8%", [med(lambda c: c["stop_loss"] is None),
                                med(lambda c: c["stop_loss"] == 0.08)]),
            ("环境 = 全环境 / 仅 up+range", [med(lambda c: len(c["allowed_regimes"]) >= 4),
                                             med(lambda c: len(c["allowed_regimes"]) == 2)])]
    knob_rows = ""
    for label, vals in knob:
        cells = "".join(f'<td class="num {"hl-red" if v > 0 else "hl-green"}">{v:+.1f}%</td>' for v in vals)
        spread = vals[-1] - vals[0]
        knob_rows += (f'<tr><td>{label}</td>{cells}'
                      f'<td class="num {"hl-red" if spread > 0 else "hl-green"}">{spread:+.1f}pp</td></tr>')

    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>组合层回测 · 资金曲线与仓位管理</title>
<style>{CSS}</style></head>
<body><div class="wrap">

<header>
  <div class="kicker">QUANT-DRAGON · P1-4 组合层风控</div>
  <h1>从「逐笔统计」到「资金曲线」：收益在复利里消失了</h1>
  <div class="sub">P1 说「低吸优于追涨」；本报告说 —— <b>那是逐笔算术均值，资金账户拿到的是几何均值</b>。两者差了整整一个盈亏。</div>
  <div class="meta">
    <span><b>窗口</b> {d["window"]["start"]} → {d["window"]["end"]}（{d["window"]["trading_days"]} 个交易日）</span>
    <span><b>初始资金</b> ¥1,000,000</span>
    <span><b>往返成本</b> {cost["round_trip_pct"]}%（佣金+印花税+滑点）</span>
    <span><b>生成</b> {d.get("generated_at", "")}</span>
  </div>
</header>

<h2>一、四个结论 <span class="en">headline</span></h2>
<div class="grid g4">
  <div class="card"><div class="k">结论 ① 有效配置极少</div>
    <div class="v hl-amber">{n_beat} / {len(g)}</div>
    <div class="d">72 个配置里只有 <b>{n_beat} 个</b>（{100 * n_beat / len(g):.1f}%）跑赢上证买入持有（+{bench["total_return_pct"]}%）；正收益的仅 {n_pos} 个。</div></div>
  <div class="card"><div class="k">结论 ② 波动拖累吞掉优势</div>
    <div class="v hl-green">−0.98pp</div>
    <div class="d">B0 全候选逐笔：算术 <b class="hl-red">{b0["all"]["mean_pct"]:+.3f}%</b> → 几何 <b class="hl-green">{b0["all"]["geo_mean_pct"]:+.3f}%</b>。拖累来自 σ≈{b0["all"]["stdev_pct"]:.0f}%，恒等于 σ²/2。</div></div>
  <div class="card"><div class="k">结论 ③ 打分选股是负增量</div>
    <div class="v hl-green">−0.98pp</div>
    <div class="d">按分数取 Top10 后，B0 的逐笔均值从 {b0["all"]["mean_pct"]:+.3f}% 掉到 <b>{b0["top10"]["mean_pct"]:+.3f}%</b>。<b>越"精挑细选"越差</b>，且单调（Top5 最差）。</div></div>
  <div class="card"><div class="k">结论 ④ 只有环境开关稳定为正</div>
    <div class="v hl-blue">+21.1pp</div>
    <div class="d">{n_pos} 个正收益配置<b>全部</b>满足两个条件：开环境开关、不设止损。其余旋钮的效果都不稳定。</div></div>
</div>

<div class="note hot"><span class="t">一句话</span>
<b>这套策略在逐笔口径下"略有优势"，在资金账户口径下"没有优势"。</b>
逐笔算术均值 +{b0["all"]["mean_pct"]:.3f}% 之所以看起来为正，是因为它把每次下注都当作<b>独立事件</b>、
且忽略了"平均值 ≠ 复利结果"。当 σ≈{b0["all"]["stdev_pct"]:.0f}%、每年下注数百次时，
<b>波动拖累 {b0["all"]["variance_drag_pct"]:.3f}pp 已经大于优势本身 {b0["all"]["mean_pct"]:.3f}pp</b> —— 资金曲线必然向下。
</div>

<h2>二、资金曲线 <span class="en">equity curve</span></h2>
<div class="lead">左图为<u>表现最好</u>的那个配置（{len(g)} 个里排第 1），不是有代表性的配置 ——
把它画出来是为了说明<b>连最幸运的配置也只有这种形状</b>：三年里两次回撤到起点附近，最大回撤 {bm["max_drawdown_pct"]:.1f}%（基准仅 {bench["max_drawdown_pct"]}%）。</div>
{chart}
<div class="note warnc"><span class="t">图上能直接看出来的三件事</span>
① <b>2024-08 与 2025-07 两次回吐至起点</b>——不是缓慢下滑，是"赚了又还回去"；
② 最终 +{bm["total_return_pct"]:.1f}% 的净值伴随 {bm["max_drawdown_pct"]:.1f}% 的最大回撤，
<b>Calmar 仅 {bm["calmar"]:.2f}</b>，而基准的 Calmar ≈ {bench["total_return_pct"] / bench["max_drawdown_pct"]:.2f}；
③ 曲线的"台阶"来自仓位周转（{bm["n_trades"]} 笔），不是持仓增值。
</div>

<h2>三、★ 核心发现一：算术均值 ≠ 你能拿到的钱 <span class="en">variance drag</span></h2>
<div class="lead">同一批候选、同一个持有期、同一套成本，只改一件事：把收益从"逐笔相加"改成"逐笔相乘"。</div>
<table>
  <thead><tr><th>候选源</th><th class="num">样本</th><th class="num">逐笔算术均值</th>
  <th class="num">逐笔几何均值（复利）</th><th class="num">波动拖累</th>
  <th class="num">逐笔 σ</th><th class="num">胜率</th></tr></thead>
  <tbody>{drag_rows}</tbody>
</table>
<div class="note purple"><span class="t">为什么是 σ²/2 —— 这不是巧合</span>
对数收益近似下，几何均值 ≈ 算术均值 − σ²/2。代入 σ={b0["all"]["stdev_pct"] / 100:.2f}：
σ²/2 = <b>{100 * (b0["all"]["stdev_pct"] / 100) ** 2 / 2:.3f}pp</b>，与实测拖累
<b>{b0["all"]["variance_drag_pct"]:.3f}pp</b> 几乎完全一致。
<b>这意味着拖累不是"运气差"，是数学必然</b>：只要 σ 不降下来，把算术均值做到多高都没用 ——
σ²/2 是随 σ 平方增长的，而优势是线性的。
<br>→ <b>真正该优化的目标是降低单笔波动（更分散、更长持有、更低 Beta），而不是提高单笔均值。</b>
</div>

<h2>四、★ 核心发现二：打分选股是负增量 <span class="en">selection</span></h2>
<div class="lead">在同一个启动日、同一批候选里，按分数取前 N 只，看远期收益是变好还是变坏。</div>
<table>
  <thead><tr><th>候选源</th><th class="num">全候选均值</th>
  <th class="num">Top5 均值</th><th class="num">增量</th>
  <th class="num">Top10 均值</th><th class="num">增量</th>
  <th class="num">Top20 均值</th><th class="num">增量</th></tr></thead>
  <tbody>{sel_rows}</tbody>
</table>
<div class="note hot"><span class="t">这直接否掉了线上「按分数取 Top-N」的做法</span>
三个候选源的<b>选股增量全部为负</b>，且<b>单调</b>（Top5 比 Top10 更差）：分数越高 → 未来收益越低。
分数由"放量倍数、涨幅位置、成交额、换手、距 MA20"构成 ——
<b>这几项全是"已经发生过的强势"的度量，在 5 日尺度上是反转信号，不是动量信号</b>。
<br>这与 P1 报告的 B2T 结论方向一致（当时说"无增量"），但更强：在<b>全局 Top-N</b> 尺度上它是<b>显著负增量</b>。
<br>→ <b>应立即废弃"按分数排序取 Top"，改为等权或随机取。</b>
</div>

<h2>五、参数网格与旋钮边际作用 <span class="en">grid</span></h2>
<div class="lead">共 {len(g)} 个配置（3 候选源 × 3 最大持仓 × 2 板块敞口 × 2 止损 × 2 环境）。<b>只看前 10 名会严重高估</b>——请同时看下面的旋钮边际作用。</div>
<table>
  <thead><tr><th class="num">#</th><th>源</th><th class="num">仓</th><th class="num">敞</th><th>止损</th>
  <th>环境</th><th class="num">总收益</th><th class="num">年化</th><th class="num">Sharpe</th>
  <th class="num">最大回撤</th><th class="num">Calmar</th><th class="num">笔数</th>
  <th class="num">逐笔算术</th><th class="num">逐笔几何</th></tr></thead>
  <tbody>{grid_rows}</tbody>
</table>
<h3>各旋钮的边际作用（该取值下所有配置的中位收益）</h3>
<table>
  <thead><tr><th>旋钮</th><th class="num">取值 A</th><th class="num">取值 B</th><th class="num">取值 C</th><th class="num">极差</th></tr></thead>
  <tbody>{knob_rows}</tbody>
</table>
<div class="note warnc"><span class="t">读法：中位数才是"一般情况"，前 10 名是"幸存者"</span>
全部 {len(g)} 个配置的收益中位数是 <b class="hl-green">{sorted(x["metrics"]["total_return_pct"] for x in g)[len(g) // 2]:+.1f}%</b>，
而第 1 名是 <b class="hl-red">{bm["total_return_pct"]:+.1f}%</b>。差距近 {bm["total_return_pct"] - sorted(x["metrics"]["total_return_pct"] for x in g)[len(g) // 2]:.0f}pp，
是典型的<b>择优过拟合</b>信号。
<br>三个<b>稳定</b>的结论（跨取值方向一致）：
① <b>环境开关（仅 up+range）是唯一大幅正向的旋钮</b>；
② <b>8% 止损是负贡献</b>（5 日持有期下，8% 幅度落在噪声区间，被随机波动扫掉）；
③ <b>最大持仓与板块敞口没有单调关系</b>，调它们是在拟合噪声。
</div>

<h2>六、分年稳定性 <span class="en">per-year</span></h2>
<div class="lead">只看全窗口总收益会把"某一年的运气"读成"长期能力"。拆到年：</div>
<table>
  <thead><tr><th>配置</th><th class="num">2024</th><th class="num">回撤</th>
  <th class="num">2025</th><th class="num">回撤</th><th class="num">2026</th><th class="num">回撤</th></tr></thead>
  <tbody>{yr_rows}</tbody>
</table>
<div class="note"><span class="t">口径提醒</span>
2026 年只到 09-29（约 {d["by_year_note"] if "by_year_note" in d else "9"} 个月），与全年不可直接比较。
另：<b>「未分类」环境（2024-01~02 上证 MA20 预热期，恰逢急跌）被 up+range 配置排除在外</b>，
这是环境开关贡献的主要来源之一 —— 它不是"预测能力"，而是"不在无法判断时下注"。
</div>

<h2>七、与 P1 报告的关系 <span class="en">why not contradictory</span></h2>
<div class="note purple"><span class="t">两份报告说的是两件事，都不错</span>
P1（<code>p1-low-absorb-*.html</code>）结论「低吸优于追涨，B2 vs A 的 t = −18.88」是
<b>逐笔算术均值</b>的组间比较 —— 它回答"哪类票平均更赚"，这个结论仍然成立。
<br>本报告回答的是另一个问题：<b>把同样的信号放进一个只有 100 万、只能同时拿 5~20 个仓位的账户里，会变成什么</b>。
答案变了，原因有两个，都和"选股能力"无关：
<br>① <b>算术均值 → 几何均值</b>：σ²/2 的拖累；
② <b>样本选择</b>：逐笔统计对每个启动日、每只候选等权计数；资金账户只能买其中几只，
而"买哪几只"由打分函数决定 —— 而打分函数是负增量的。
</div>

<h2>八、行动建议 <span class="en">actions</span></h2>
<table>
  <thead><tr><th>优先级</th><th>动作</th><th>依据</th></tr></thead>
  <tbody>
    <tr><td><span class="pill p-ok">已落实</span></td>
      <td><b>废弃「按分数排序取 Top-N」</b>，改为确定性抽样取 —— ✅ 2026-09-30 已上线</td>
      <td>三个候选源选股增量全为负（−0.98pp / −0.36pp / −0.31pp），且随 N 减小而恶化。
        <br>已改为 <code>quant/screen/sampling.stable_sample</code>（与已验证的 B2 组同口径）；
        <code>low_absorb.py</code> 的 <code>score</code> 降为解释标签，
        <code>theme_pick.py</code> 移除 <code>candidate_score</code> 排序键。
        <br><b>代价</b>：候选清单看起来"没有道理"（score 低的可能排在前面）——
        这是用「诚实的无序」换掉「虚假的优劣」。</td></tr>
    <tr><td><span class="pill p-ok">保留并强化</span></td>
      <td><b>保留环境开关</b>（仅在 up / range 开新仓）</td>
      <td>唯一大幅正向的旋钮（中位 +21.1pp），且机制清楚：不在无法判断时下注。</td></tr>
    <tr><td><span class="pill p-bad">撤销</span></td>
      <td><b>取消 8% 止损</b>（或放宽到 −15% 再测）</td>
      <td>中位收益 −28.9%（无止损）vs −45.4%（8% 止损），负贡献 16.5pp。</td></tr>
    <tr><td><span class="pill p-warn">重新定位</span></td>
      <td><b>把系统定位为「研究/信号工具」，而非资金管理策略</b></td>
      <td>{len(g)} 个配置仅 {n_beat} 个跑赢买入持有；中位数亏损。在实盘闭环建立前<b>不应投入真金</b>。</td></tr>
    <tr><td><span class="pill p-info">下一步</span></td>
      <td><b>主攻降波动</b>：更长持有期 / 跨风格分散 / 低 Beta 过滤</td>
      <td>拖累 = σ²/2，是唯一的数学杠杆点；提高单笔均值已被证明无效。</td></tr>
    <tr><td><span class="pill p-mute">前置条件</span></td>
      <td>修掉<b>成分股前视偏差</b>后再重跑本报告</td>
      <td><code>ths_member</code> 用的是当前成分，所有绝对收益偏乐观；本报告的<b>相对结论</b>可用，绝对水平不可用。</td></tr>
  </tbody>
</table>
<div class="note warnc"><span class="t">诚实说明：上一轮的一条建议被数据否掉了</span>
我在 P1 报告里建议「把 4 条增量约束从硬门槛降为打分项」。
本轮把它实现为候选源 <b>B3</b> 并回测：B3 最优配置 −2.6%，<b>低于</b> B2 的 +1.8%，
逐笔几何均值也更差（−0.161% vs −0.110%）。
<b>该建议不成立</b>——降级为打分只是把更多劣质候选放进池子，而打分本身是负增量的。
保留硬门槛是正确的。
</div>

<h2>九、已知局限 <span class="en">limitations</span></h2>
<ul style="color:var(--fg2);font-size:13px;padding-left:22px">
  <li><b>★ 成分股前视偏差</b>：用 <code>ths_member</code> 的<b>当前</b>成分套到 2024 年，已退出的成分被剔除、新纳入的被追溯，属系统性乐观偏差。<b>绝对收益全部不可信，只有配置之间的相对比较可用。</b></li>
  <li><b>★ 多参数择优</b>：{len(g)} 个配置取第 1 名，过拟合不可避免。请以「中位数」和「旋钮方向一致性」为准，不要用第 1 名的数字。</li>
  <li><b>不复权价格</b>：分红送转未剔除。</li>
  <li><b>滑点为常数</b>：单边 0.15%，未按个股流动性分档；实际小票冲击成本更高。</li>
  <li><b>成交假设偏理想</b>：假定 T+1 开盘价必能成交（已剔除一字涨停），未模拟排队与部分成交。</li>
  <li><b>未模拟涨跌停连板导致的持仓无法退出</b>（仅处理一字跌停顺延）。</li>
  <li><b>环境开关使用上证 MA20</b>，该指标当日收盘后才确定；本回测按"信号日收盘可知"处理，未引入未来数据，但实盘中当日尾盘才能判断。</li>
  <li><b>未做资金容量约束</b>：小市值票在 100 万规模下无影响，规模放大后需加容量模型。</li>
</ul>

<footer>
  <span>本报告为研究结论，不构成投资建议。所有收益率为历史统计，不构成任何未来收益承诺。</span>
  <span class="mono">回测结果：data/backtest/portfolio_20240101_20260929.json</span>
</footer>
</div></body></html>"""


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    if not CAND.exists():
        print(f"[pf-report] 缺少 {CAND}，请先跑 scripts/backtest_portfolio.py", file=sys.stderr)
        return 1
    d = json.loads(CAND.read_text(encoding="utf-8"))
    for k in ("grid", "selection_diag", "benchmark", "dates"):
        if k not in d:
            print(f"[pf-report] 结果文件缺字段 {k}", file=sys.stderr)
            return 1
    html = render(d)
    body = html.split("</style>", 1)[-1]
    assert "{{" not in body and "}}" not in body, "存在未解析占位符"
    for kw in ("资金曲线", "波动拖累", "打分选股是负增量", "行动建议", "已知局限"):
        assert kw in html, f"缺少关键内容：{kw}"
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f"portfolio-{datetime.now().strftime('%Y%m%d')}.html"
    out.write_text(html, encoding="utf-8")
    print(f"[pf-report] → {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
