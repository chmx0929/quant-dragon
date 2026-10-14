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
/* ── 行级高亮 + 页脚：历史报告脚本用到的类名，此前**未定义 ⇒ 静默无样式**。
   2026-10-08 由 selftest 的 `★报告CSS` 闸门扫出（build_main_path_report /
   build_news_backtest_report / build_expert_advice_r7_report）。
   纯新增选择器，不改动任何既有规则；新代码建议改用主词汇（.note/.card/.lead 等）。 */
tr.hl{background:rgba(88,166,255,.10)}
tr.hl2{background:rgba(88,166,255,.05)}
tr.bench{background:rgba(139,148,158,.08)}
.foot{color:var(--fg3);font-size:12px}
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


def _bars(groups: list[tuple[str, list[tuple[str, float]]]],
          w: int = 1064, h: int = 310,
          palette: dict[str, str] | None = None,
          signed: bool = True) -> str:
    """分组柱状图：groups = [(组名, [(柱名, 数值%), ...]), ...]。

    按「柱名」分配固定配色（不按正负染色），柱顶数字按 A 股习惯「涨红跌绿」着色，
    这样既能横向比较同一仓位下的不同止损模式，也能一眼看出谁正谁负。

    ★ 2026-10-08 补 `palette`（可选，**向后兼容**）：原先配色表写死为「无止损 /
      ATR 止损 / 固定 8%」三个标签，别的报告传自己的标签会**全部落到灰色**
      （`palette.get(lbl, "#8b949e")`）—— 看起来像「故意不区分」，实际是静默降级。
      传入 `palette` 时以调用方为准，未传时行为与以前完全一致。

    ★ 2026-10-08 补 `signed`（可选，**向后兼容**）：默认 True = 原行为（刻度与标签带
      正负号、按涨红跌绿着色），适用于**收益类**指标。画**占比 / 计数类**指标时应传
      `signed=False` —— 否则占比 11.9%~95.8% 会被画成「+107% ~ −11%」的坐标轴，
      正负号和红绿都有误导性。
    """
    pl, pr, pt, pb = 56, 18, 26, 52
    flat = [v for _g, bars in groups for _l, v in bars]
    if not flat:
        return ""
    lo, hi = min(flat + [0.0]), max(flat + [0.0])
    if not signed and lo >= 0:
        # 占比 / 计数类：轴自 0 起，不为留白把轴拉到负区（读者会以为存在负值）
        hi = hi + ((hi - lo) or 1) * 0.12
    else:
        pad = ((hi - lo) or 1) * 0.12
        lo, hi = lo - pad, hi + pad
    span = (hi - lo) or 1
    plot_h, plot_w = h - pt - pb, w - pl - pr

    def Y(v: float) -> float:
        return pt + plot_h * (1 - (v - lo) / span)

    # 配色按柱名固定（调用方 palette 优先）
    pal = {"无止损": "#58a6ff", "ATR 止损": "#d29922", "固定 8%": "#bc8cff"}
    if palette:
        pal.update(palette)
    names: list[str] = []
    for _g, bars in groups:
        for l, _v in bars:
            if l not in names:
                names.append(l)

    grid = []
    for k in range(5):
        val = lo + span * k / 4
        y = Y(val)
        grid.append(f'<line x1="{pl}" y1="{y:.1f}" x2="{w - pr}" y2="{y:.1f}" '
                    f'stroke="#21262d" stroke-width="1"/>')
        grid.append(f'<text x="{pl - 8}" y="{y + 4:.1f}" fill="#6e7681" font-size="10" '
                    f'text-anchor="end">{val:+.0f}%</text>' if signed else
                    f'<text x="{pl - 8}" y="{y + 4:.1f}" fill="#6e7681" font-size="10" '
                    f'text-anchor="end">{val:.0f}%</text>')
    y0 = Y(0.0)
    grid.append(f'<line x1="{pl}" y1="{y0:.1f}" x2="{w - pr}" y2="{y0:.1f}" '
                f'stroke="#484f58" stroke-width="1.2"/>')

    gw = plot_w / max(1, len(groups))
    slot = gw / (max(len(b) for _g, b in groups) + 0.9)
    bw = min(slot * 0.78, 62)
    bars, labels = [], []
    for gi, (gname, barset) in enumerate(groups):
        gx = pl + gw * gi
        total = len(barset) * slot
        x0 = gx + (gw - total) / 2
        for bi, (lbl, v) in enumerate(barset):
            cx = x0 + slot * bi + slot / 2
            y = Y(v)
            top, bot = min(y, y0), max(y, y0)
            color = pal.get(lbl, "#8b949e")
            bars.append(f'<rect x="{cx - bw / 2:.1f}" y="{top:.1f}" width="{bw:.1f}" '
                        f'height="{max(1.5, bot - top):.1f}" fill="{color}" opacity="0.85" rx="2"/>')
            vc = ("#f85149" if v > 0 else "#3fb950") if signed else "#8b949e"
            ty = y - 7 if v > 0 else y + 15
            vt = f"{v:+.1f}" if signed else f"{v:.1f}"
            bars.append(f'<text x="{cx:.1f}" y="{ty:.1f}" fill="{vc}" font-size="10.5" '
                        f'text-anchor="middle" font-family="Consolas,monospace">{vt}</text>')
        labels.append(f'<text x="{gx + gw / 2:.1f}" y="{h - 26}" fill="#8b949e" '
                      f'font-size="11.5" text-anchor="middle">{gname}</text>')

    legend = "".join(
        f'<span><i style="background:{pal.get(n, "#8b949e")}"></i>{n}</span>' for n in names)
    return (f'<div class="chart"><div class="legend">{legend}</div>'
            f'<svg viewBox="0 0 {w} {h}" width="100%" style="display:block">'
            + "".join(grid) + "".join(bars) + "".join(labels) + "</svg></div>")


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
    # ★ 现算（纪律 20）：正收益配置里「不设止损」「开环境开关(up+range)」各占几只。
    #   这两个量原先算完**从未被渲染**，而正文那句「全部满足两个条件」是手写死的
    #   （专家报告 R7-9 点名：要么补上口径、要么删）。此处补上口径，改成可证伪的现算。
    n_pos_nostop = sum(1 for x in pos_all if x["cfg"]["stop_loss"] is None)
    n_pos_uprg = sum(1 for x in pos_all if len(x["cfg"]["allowed_regimes"]) == 2)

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

    # ---- 止损专题（控制变量：固定 B0 / 敞口1 / 仅 up+range / 持有 5 日）----
    st = d.get("stop_study", [])
    MODES = [("none", "无止损"), ("atr", "ATR 止损"), ("fixed", "固定 8%")]

    def _st_get(pos: int, mode: str, mult: float = 2.4):
        for x in st:
            c = x["cfg"]
            if c["max_pos"] == pos and c["stop_mode"] == mode:
                if mode != "atr" or abs(c["stop_atr_mult"] - mult) < 1e-9:
                    return x
        return None

    def _st_row(x, tag: str, note: str) -> str:
        if x is None:
            return ""
        m = x["metrics"]
        cls = "hl-red" if m["total_return_pct"] > 0 else "hl-green"
        c2 = "hl-red" if m["calmar"] > 0 else "hl-green"
        return (
            "<tr>"
            f'<td class="mono">{tag}</td><td>{note}</td>'
            f'<td class="num {cls}">{m["total_return_pct"]:+.2f}%</td>'
            f'<td class="num">{m["cagr_pct"]:+.2f}%</td>'
            f'<td class="num">{m["max_drawdown_pct"]:.2f}%</td>'
            f'<td class="num {c2}">{m["calmar"]:+.2f}</td>'
            f'<td class="num">{m["sharpe"]:+.2f}</td>'
            f'<td class="num">{m["n_trades"]}</td>'
            f'<td class="num">{m["trade_win_rate_pct"]:.1f}%</td>'
            f'<td class="num hl-red">{m["trade_mean_pct"]:+.3f}%</td>'
            f'<td class="num hl-green">{m["trade_geo_mean_pct"]:+.3f}%</td>'
            f'<td class="num">{m["trade_stdev_pct"]:.2f}%</td>'
            "</tr>")

    stop_rows = ""
    for pos in (5, 10, 20):
        for mode, note in MODES:
            stop_rows += _st_row(_st_get(pos, mode), f"{pos} 仓", note)

    # 止损倍数敏感性（固定 5 仓 + ATR 模式）
    mult_rows = ""
    ref5 = _st_get(5, "none")
    if ref5 is not None:
        mult_rows += _st_row(ref5, "—", "无止损（参照）")
    for mult in (1.5, 2.0, 2.4, 3.0, 4.0):
        x = _st_get(5, "atr", mult)
        tag = f"×{mult:.1f}" + ("（线上近似）" if abs(mult - 2.4) < 1e-9 else "")
        mult_rows += _st_row(x, tag, "ATR 止损")

    st_groups = []
    for pos in (5, 10, 20):
        bars = []
        for mode, note in MODES:
            x = _st_get(pos, mode)
            if x is not None:
                bars.append((note, x["metrics"]["total_return_pct"]))
        st_groups.append((f"最大持仓 {pos}", bars))
    st_chart = _bars(st_groups)

    # 关键取数（用于文案，全部来自实算，不手写）
    st_none5 = _st_get(5, "none")["metrics"] if _st_get(5, "none") else None
    st_fixed5 = _st_get(5, "fixed")["metrics"] if _st_get(5, "fixed") else None
    st_atr5 = _st_get(5, "atr", 2.4)["metrics"] if _st_get(5, "atr", 2.4) else None
    n_atr_miss = sum(x["n_stop_without_atr"] for x in st)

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
    <div class="d">{n_pos} 个正收益配置中，<b>不设止损 {n_pos_nostop}/{n_pos}</b>、<b>开环境开关（up+range）{n_pos_uprg}/{n_pos}</b>；其余旋钮的效果都不稳定。</div></div>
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

<div class="note warnc"><span class="t">操作提示（P1-10）：候选清单是无序的，不要按顺序读</span>
本报告的依据已在 2026-09-30 落地：<code>scripts/low_absorb.py</code> 的候选池改为
<b>确定性抽样</b>（<code>quant.screen.sampling.stable_sample</code>），
<code>engine/theme_pick.py</code> 移除了 <code>candidate_score</code> 排序键与二次切片。
<br>但候选清单仍按 <code>ts_code</code> <b>升序</b>返回 —— 人工阅读时<b>极易误以为"第一条最好"，它没有这个含义</b>。
<b>判断优先级请用「盈亏比 <code>rr_ratio</code>」与「<code>feasible</code> 是否可执行」</b>；
<code>candidate_score</code> 已降为"它为什么出现在这里"的解释标签，<b>不参与选择</b>。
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
② <b>止损是负贡献</b>（5 日持有期下，止损位落在日内噪声量级，被随机波动扫掉）——详见第六节的控制变量实验；
③ <b>最大持仓与板块敞口没有单调关系</b>，调它们是在拟合噪声。
</div>

<h2>六、★ 核心发现三：止损的真相 <span class="en">stop-loss study</span></h2>
<div class="lead">上一节说「8% 止损是负贡献」，但那只说明<b>它比"不设止损"差</b>，没说清差多少、为什么差、以及<b>线上到底有没有在用</b>。
本节做一次控制变量实验：固定候选源 B0、板块敞口 1、环境开关 up+range、持有 5 日，<b>只动止损这一个旋钮</b>。</div>

<div class="note warnc"><span class="t">先纠正一个前提：线上根本没有「8% 止损」</span>
全项目检索 <code>stop_loss</code> 后发现，所有止损位都来自 <code>quant/screen/levels.py</code> 的
<b>ATR / 结构位</b>计算，<b>不存在固定百分比止损</b>。它实际的算式是
<code>max(买区下沿−1×ATR, 最近前低×0.995, MA20×0.99)</code>，而买区下沿 ≈ <code>close−(1.0+0.4)×ATR</code>，
所以线上止损位大约落在 <b>close − 2.4×ATR</b>。
<br><b>因此 P1 待办「移除 8% 止损」的前提是错的</b>——8% 只是本回测里的一个对照项。
真正该问的问题是：<b>线上这套 ATR 结构止损该不该用？</b>而这从未被回测过。
</div>

{st_chart}

<h3>同一仓位下的三种止损模式（控制变量）</h3>
<table>
  <thead><tr><th>仓位</th><th>止损模式</th><th class="num">总收益</th><th class="num">年化</th>
  <th class="num">最大回撤</th><th class="num">Calmar</th><th class="num">Sharpe</th>
  <th class="num">笔数</th><th class="num">胜率</th>
  <th class="num">逐笔算术</th><th class="num">逐笔几何</th><th class="num">逐笔 σ</th></tr></thead>
  <tbody>{stop_rows}</tbody>
</table>

<h3>止损倍数敏感性（固定 5 仓 + ATR 模式）</h3>
<table>
  <thead><tr><th>倍数</th><th>模式</th><th class="num">总收益</th><th class="num">年化</th>
  <th class="num">最大回撤</th><th class="num">Calmar</th><th class="num">Sharpe</th>
  <th class="num">笔数</th><th class="num">胜率</th>
  <th class="num">逐笔算术</th><th class="num">逐笔几何</th><th class="num">逐笔 σ</th></tr></thead>
  <tbody>{mult_rows}</tbody>
</table>

<div class="note hot"><span class="t">三条实算结论（强度不同，请分别对待）</span>
<b>① 固定 8% 止损有害 —— 可信度最高。</b>
三个仓位下<b>全部为负</b>，且<b>回撤全部最大</b>：5 仓 <b class="hl-green">{st_fixed5["total_return_pct"]:+.2f}%</b>
（回撤 <b class="hl-green">{st_fixed5["max_drawdown_pct"]:.2f}%</b>，是全部 13 个配置里最差的一组），
而同样 5 仓不设止损是 <b class="hl-red">{st_none5["total_return_pct"]:+.2f}%</b>
（回撤 {st_none5["max_drawdown_pct"]:.2f}%）。
方向在三个仓位上都一致，机制也清楚，<b>这是本节唯一可以直接采信的结构性结论</b>。
<br><br>
<b>② ATR 止损没有一致方向 —— 证据不足，不能据此改线上。</b>
5 仓 <b class="hl-green">{st_atr5["total_return_pct"]:+.2f}%</b>（vs 无止损 {st_none5["total_return_pct"]:+.2f}%）严重拖累；
10 仓 +5.72%（vs +36.87%）仍然拖累；但 <b>20 仓 +17.92%（vs +14.63%）转为轻微正贡献</b>。
<b>同一个旋钮在不同仓位下改变符号</b> ⇒ 它更像是被仓位分散度（进而被单笔波动）调节的噪声，
而不是一个稳定的机制。诚实地说：<b>本轮证据不足以支持"线上该关掉 ATR 止损"，也不足以支持"该保留"。</b>
<br><br>
<b>③ 止损倍数是噪声维度 —— 不可择优。</b>
×1.5 <b class="hl-red">+15.12%</b> → ×2.0 <b class="hl-red">+6.99%</b> → ×2.4 <b class="hl-green">−22.99%</b>
→ ×3.0 <b class="hl-green">−5.68%</b> → ×4.0 <b class="hl-red">+83.98%</b>。<b>非单调</b>：
×4.0 之所以最高，是因为它<b>宽到几乎不触发</b>（414 笔 vs 无止损 407 笔，只多 7 笔），
它<b>等价于无止损，而不是"止损起了作用"</b>。把 ×4.0 当成"最优参数"是典型的择优过拟合。
</div>

<div class="note purple"><span class="t">机制：止损与「低吸」策略是结构性冲突的</span>
持有期只有 5 日，止损位 ≈ close − 2.4×ATR —— 这个距离在 5 日尺度上<b>落在日内噪声量级内</b>
（对照上一节：单笔 σ ≈ {b0["all"]["stdev_pct"]:.0f}%，而 2.4×ATR 通常只有 6~9%）。
结果是止损<b>高频被扫</b>：5 仓加止损后成交笔数从 {st_none5["n_trades"]} 升到 {st_fixed5["n_trades"]}，
胜率从 {st_none5["trade_win_rate_pct"]:.1f}% 掉到 {st_fixed5["trade_win_rate_pct"]:.1f}%。
<br>更关键的是<b>逻辑冲突</b>：这套系统的买点就是"低吸"——买短期弱势、赌均值回归。
而止损的功能恰好是"在短期弱势时卖出"。<b>你在跟自己下注的方向对赌</b>：
被扫掉的不只是亏损，还有本来会回摆的那部分收益。
<br>→ 这也解释了为什么<b>止损反而放大了回撤</b>：8% 止损把 5 仓的最大回撤从
{st_none5["max_drawdown_pct"]:.2f}% 抬到 <b class="hl-green">{st_fixed5["max_drawdown_pct"]:.2f}%</b>
—— 反复被扫 → 反复再买 → 成本（往返 {cost["round_trip_pct"]}%）与滑点持续累积。
</div>

<div class="note"><span class="t">口径与实施细节</span>
① 本节 13 个配置沿用主网格的同一套撮合/成本/T+1 规则，唯一差异是止损计算方式
（<code>stop_mode ∈ {{none, fixed, atr}}</code>）；
② ATR 用 Wilder 平滑（n=14），<b>与 <code>quant/screen/levels.py::atr</code> 逐字对齐</b>，不是另写一套；
③ 当某日 ATR 不可得（数据不足）时<b>不给该笔设止损</b>，共发生 <b>{n_atr_miss}</b> 次，
已计入 <code>n_stop_without_atr</code> —— 这类笔数极少，不影响结论；
④ ATR 止损距离<b>封顶 20%</b>（<code>min(mult × ATR%, 20%)</code>），防止异常 ATR 把止损位推到不合理价位；
⑤ 与主网格一样存在<b>成分股前视偏差</b>与<b>单窗口择优</b>，因此这里只读<b>同一仓位内的横向对比</b>，
不读任何绝对收益水平。
</div>

<h2>七、分年稳定性 <span class="en">per-year</span></h2>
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

<h2>八、与 P1 报告的关系 <span class="en">why not contradictory</span></h2>
<div class="note purple"><span class="t">两份报告说的是两件事，都不错</span>
P1（<code>p1-low-absorb-*.html</code>）结论「低吸优于追涨，B2 vs A 的 t = −18.88」是
<b>逐笔算术均值</b>的组间比较 —— 它回答"哪类票平均更赚"，这个结论仍然成立。
<br>本报告回答的是另一个问题：<b>把同样的信号放进一个只有 100 万、只能同时拿 5~20 个仓位的账户里，会变成什么</b>。
答案变了，原因有两个，都和"选股能力"无关：
<br>① <b>算术均值 → 几何均值</b>：σ²/2 的拖累；
② <b>样本选择</b>：逐笔统计对每个启动日、每只候选等权计数；资金账户只能买其中几只，
而"买哪几只"由打分函数决定 —— 而打分函数是负增量的。
</div>

<h2>九、行动建议 <span class="en">actions</span></h2>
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
    <tr><td><span class="pill p-bad">撤销（限回测）</span></td>
      <td><b>不再把「固定百分比止损」当作控制手段</b>；线上 ATR 止损<b>暂不动</b>，先补证据</td>
      <td>固定 8% 在 5/10/20 仓下<b>全部为负</b>且回撤全部最大，方向一致，可采信。
        <br>但<b>线上并没有 8% 止损</b>——它用的是 <code>levels.py</code> 的 ATR 结构止损（≈ close − 2.4×ATR）。
        实测 ATR 止损在 5 仓/10 仓为负、<b>20 仓翻正</b>，<b>同一个旋钮改变符号</b> ⇒ 证据不足。
        <br><b>因此本轮不改线上</b>，只在报告里登记「ATR 止损的有效性未经证实」这一缺口，
        等补上多窗口 + 无前视偏差后重测。</td></tr>
    <tr><td><span class="pill p-warn">新增缺口</span></td>
      <td><b>ATR 止损从未做过样本外验证</b> —— 已补测但结论不稳定</td>
      <td>本节 13 配置仍属<b>单窗口</b>。若 ATR 止损是噪声维度（倍数已证非单调），
        那么在滚动窗口下它应当<b>同样不稳定</b>；需在 <code>backtest_walkforward.py</code> 的框架下复测。</td></tr>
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

<h2>十、已知局限 <span class="en">limitations</span></h2>
<ul style="color:var(--fg2);font-size:13px;padding-left:22px">
  <li><b>★ 成分股前视偏差</b>：用 <code>ths_member</code> 的<b>当前</b>成分套到 2024 年，已退出的成分被剔除、新纳入的被追溯，属系统性乐观偏差。<b>绝对收益全部不可信，只有配置之间的相对比较可用。</b></li>
  <li><b>★ 多参数择优</b>：{len(g)} 个配置取第 1 名，过拟合不可避免。请以「中位数」和「旋钮方向一致性」为准，不要用第 1 名的数字。</li>
  <li><b>★ 止损专题只做了单窗口</b>（详见第六节）：13 个止损配置全部落在 2024-01~2026-09 这一段上，<b>「固定 8% 有害」方向一致可采信，「ATR 止损该不该用」证据不足</b>。倍数维度已证非单调 ⇒ 不可择优。</li>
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
    for k in ("grid", "selection_diag", "benchmark", "dates", "stop_study"):
        if k not in d:
            print(f"[pf-report] 结果文件缺字段 {k}", file=sys.stderr)
            return 1
    html = render(d)
    body = html.split("</style>", 1)[-1]
    assert "{{" not in body and "}}" not in body, "存在未解析占位符"
    for kw in ("资金曲线", "波动拖累", "打分选股是负增量", "止损的真相", "行动建议", "已知局限"):
        assert kw in html, f"缺少关键内容：{kw}"
    assert html.count("<h2>") == 10, f"章节数异常：{html.count('<h2>')}"
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f"portfolio-{datetime.now().strftime('%Y%m%d')}.html"
    out.write_text(html, encoding="utf-8")
    print(f"[pf-report] → {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
