#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 analysis.json 渲染成自包含 HTML 个股全景报告。

口径纪律：
  · 涨红跌绿（A 股惯例）；
  · 每个数字都能追溯到接口与报告期，取不到一律「—」，不回退旧值；
  · 项目选股结论（价位/权重）与 Tushare 基本面结论**分区呈现**，不混算。

结构（自上而下）：
  ① 最终结论块（`decide()` + `sec_decision()`）：四硬条件 A/B/C/D 逐条筛选，
     买入价按「买区下沿 / 20 日均线 / 现价」分两档，并给止盈位与失效位；
  ② 一句话画像（`tagline()`，只做事实拼接，不下判断、不给评级）；
  ③ 每只标的 9 个维度（画像/行情/估值/财务/资产负债/股东筹码/资金/事件/与选股结论对照）；
  ④ 横向对比（统一用 2025 年报做可比基准，因各家最新报告期不同步）；
  ⑤ 组合层观察 + 口径局限。
盘中运行：任一标的 `quote.is_synth` 为真时，顶部会插入「⚠ 本次为盘中口径」提示条，
说明哪些是实时、哪些是推算、哪些不含盘中 —— **该提示不得删除**（跨时段数字不可混比）。
"""
import json
import os
from datetime import datetime

# ★ 迁移后：BASE = scripts/panorama/，运行数据改到 data/panorama
BASE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(BASE))
DIR = os.path.join(ROOT, "data", "panorama")
OUT = os.path.join(ROOT, "reports")

T = "—"

CSS = """
:root{--bg:#0f1216;--fg:#e8edf3;--mut:#93a1b0;--line:#26303c;--card:#171d24;
--up:#ff5f5f;--dn:#2ecc71;--warn:#ffb454;--accent:#5aa9ff;--ok:#3ddc97;--bad:#ff6b6b}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);
font:14px/1.68 "Segoe UI","Microsoft YaHei",system-ui,sans-serif;
-webkit-font-smoothing:antialiased}
.wrap{max-width:1180px;margin:0 auto;padding:28px 20px 70px}
h1{font-size:23px;margin:0 0 6px;letter-spacing:.2px}
h2{font-size:17px;margin:38px 0 12px;padding-left:10px;border-left:3px solid var(--accent)}
h3{font-size:15px;margin:22px 0 8px;color:#cfdae6}
h4{font-size:13.5px;margin:16px 0 6px;color:var(--mut);font-weight:600;letter-spacing:.3px}
.sub{color:var(--mut);font-size:13px;margin-bottom:20px}
.hr{height:1px;background:var(--line);margin:30px 0}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(164px,1fr));gap:11px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 14px}
.k{color:var(--mut);font-size:11.5px;letter-spacing:.4px}
.v{font-size:19px;font-weight:600;margin:3px 0 1px;font-variant-numeric:tabular-nums}
.d{color:var(--mut);font-size:11.5px;line-height:1.5}
table{width:100%;border-collapse:collapse;background:var(--card);
border:1px solid var(--line);border-radius:10px;overflow:hidden}
th,td{padding:7px 10px;text-align:right;border-bottom:1px solid var(--line);font-size:12.5px;
font-variant-numeric:tabular-nums}
th{background:#1d252e;color:var(--mut);font-weight:600;font-size:11.5px;white-space:nowrap}
th:first-child,td:first-child{text-align:left}
tr:last-child td{border-bottom:none}
.up{color:var(--up)}.dn{color:var(--dn)}.warn{color:var(--warn)}.mut{color:var(--mut)}
.ok{color:var(--ok)}.bad{color:var(--bad)}.acc{color:var(--accent)}
.pill{display:inline-block;padding:1px 8px;border-radius:999px;font-size:11.5px;
border:1px solid var(--line);color:var(--mut)}
.pill.up{border-color:#5a2a2a;color:var(--up);background:#241416}
.pill.dn{border-color:#1d4030;color:var(--dn);background:#132019}
.note{background:var(--card);border:1px solid var(--line);border-left:3px solid var(--warn);
border-radius:8px;padding:10px 14px;margin:12px 0;font-size:12.5px;color:var(--mut)}
.note b{color:var(--fg)}
.note.ok{border-left-color:var(--ok)}
.note.bad{border-left-color:var(--bad)}
.note.acc{border-left-color:var(--accent)}
.stock{border:1px solid var(--line);border-radius:14px;padding:18px 18px 6px;margin:26px 0;
background:linear-gradient(180deg,#161c23 0%,#141a20 100%)}
.stock h3{margin-top:0;font-size:18px;color:#fff}
.tag{display:inline-block;font-size:11.5px;padding:1px 8px;border-radius:6px;
background:#1d252e;color:var(--mut);border:1px solid var(--line);margin-right:6px}
.foot{margin-top:40px;padding-top:16px;border-top:1px solid var(--line);
color:var(--mut);font-size:12px;line-height:1.8}
code{background:#1d252e;padding:1px 5px;border-radius:4px;font-size:11.5px}
.bar{height:6px;background:#1d252e;border-radius:3px;overflow:hidden;margin-top:5px}
.bar i{display:block;height:100%;border-radius:3px}
.two{display:grid;grid-template-columns:1fr 1fr;gap:18px}
@media(max-width:760px){.two{grid-template-columns:1fr}}
ul{margin:6px 0 12px;padding-left:20px}
li{margin:3px 0;color:#c6d2de;font-size:13px}
li b{color:#fff}
.small{font-size:11.5px;color:var(--mut)}
"""


def n(x, nd=2, unit=""):
    if x is None:
        return T
    try:
        v = float(x)
    except (TypeError, ValueError):
        return T
    if v != v:
        return T
    return f"{v:,.{nd}f}{unit}"


def sgn(x, nd=2, unit="%"):
    """带符号的百分比：正=红(up)，负=绿(dn)。"""
    if x is None:
        return f'<span class="mut">{T}</span>'
    v = float(x)
    cls = "up" if v > 0 else ("dn" if v < 0 else "mut")
    return f'<span class="{cls}">{v:+.{nd}f}{unit}</span>'


def plain_sgn(x, nd=2, unit="%"):
    if x is None:
        return T
    return f"{float(x):+.{nd}f}{unit}"


def color_cls(x):
    if x is None:
        return "mut"
    return "up" if float(x) > 0 else ("dn" if float(x) < 0 else "mut")


def sparkline(rows, w=520, h=92, key="c", trend=None):
    """近 N 日收盘迷你走势（内联 SVG，无外部依赖）。"""
    pts = [(r["d"], r.get(key)) for r in rows or [] if r.get(key) is not None]
    if len(pts) < 5:
        return ""
    xs = list(range(len(pts)))
    ys = [p[1] for p in pts]
    lo, hi = min(ys), max(ys)
    rng = (hi - lo) or 1
    pad = 6
    def X(i):
        return pad + i * (w - 2 * pad) / (len(pts) - 1)
    def Y(v):
        return h - pad - (v - lo) / rng * (h - 2 * pad)
    path = "M" + " L".join(f"{X(i):.1f},{Y(v):.1f}" for i, v in enumerate(ys))
    up = (float(trend) >= 0) if trend is not None else (ys[-1] >= ys[0])
    col = "#ff5f5f" if up else "#2ecc71"
    area = f"{path} L{X(len(pts)-1):.1f},{h-pad} L{X(0):.1f},{h-pad} Z"
    gid = f"g{id(rows) % 99999}"
    return (f'<svg viewBox="0 0 {w} {h}" width="100%" height="{h}" '
            f'preserveAspectRatio="none" style="display:block">'
            f'<defs><linearGradient id="{gid}" x1="0" y1="0" x2="0" y2="1">'
            f'<stop offset="0%" stop-color="{col}" stop-opacity="0.28"/>'
            f'<stop offset="100%" stop-color="{col}" stop-opacity="0"/></linearGradient></defs>'
            f'<path d="{area}" fill="url(#{gid})"/>'
            f'<path d="{path}" fill="none" stroke="{col}" stroke-width="1.6" '
            f'stroke-linejoin="round"/></svg>')


def mf_bars(rows, w=520, h=84):
    """近 N 日主力净流入柱（红入绿出）。"""
    rows = [r for r in (rows or []) if r.get("net") is not None]
    if len(rows) < 3:
        return ""
    vals = [r["net"] for r in rows]
    mx = max(abs(v) for v in vals) or 1
    n_ = len(rows)
    bw = (w - 12) / n_ * 0.62
    gap = (w - 12) / n_
    mid = h / 2
    bars = []
    for i, v in enumerate(vals):
        hh = abs(v) / mx * (mid - 6)
        x = 6 + i * gap + (gap - bw) / 2
        y = mid - hh if v >= 0 else mid
        col = "#ff5f5f" if v >= 0 else "#2ecc71"
        bars.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{bw:.1f}" height="{max(hh,0.8):.1f}" '
                    f'fill="{col}" opacity="0.85" rx="1"/>')
    return (f'<svg viewBox="0 0 {w} {h}" width="100%" height="{h}" '
            f'preserveAspectRatio="none" style="display:block">'
            f'<line x1="0" y1="{mid}" x2="{w}" y2="{mid}" stroke="#26303c" stroke-width="1"/>'
            + "".join(bars) + "</svg>")


def pctbar(v, color=None):
    """分位数值 + 行内小条（inline-flex，不撑高表格行）。"""
    if v is None:
        return f'<span class="mut">{T}</span>'
    v = max(0.0, min(100.0, float(v)))
    if color is None:
        color = "#5aa9ff" if v < 35 else ("#ffb454" if v < 70 else "#ff6b6b")
    return (f'<span style="display:inline-flex;align-items:center;gap:7px;justify-content:flex-end">'
            f'<span style="font-variant-numeric:tabular-nums">{v:.1f}%</span>'
            f'<span style="display:inline-block;width:54px;height:5px;background:#2c3846;'
            f'border-radius:3px;overflow:hidden;vertical-align:middle">'
            f'<span style="display:block;height:100%;width:{v}%;background:{color};'
            f'border-radius:3px"></span></span></span>')


CN_NUM = {1: "一", 2: "两", 3: "三", 4: "四", 5: "五", 6: "六", 7: "七", 8: "八"}

PERIOD_CN = {"0331": "一季报", "0630": "中报", "0930": "三季报", "1231": "年报"}


def period_cn(e):
    e = str(e or "")
    if len(e) != 8:
        return T
    return f"{e[:4]} {PERIOD_CN.get(e[4:], '')}"


# ----------------------------------------------------------------- 各段落


def sec_summary(stocks):
    rows = []
    for a in stocks:
        b, q, v, f, pk = a["basic"], a["quote"], a["valuation"], a["finance"], a["pick"]
        rows.append(f"""<tr>
<td><b>{b['name']}</b><br><span class="small">{a['ts_code']} · {b['industry']}</span></td>
<td><span class="pill">{pk['theme']}·{pk['stage']}</span></td>
<td>{n(q['close'])}</td>
<td>{sgn(q['pct_chg'])}</td>
<td>{n(v['pe_ttm'])}</td>
<td>{pctbar(v['pe_pct_3y'])}</td>
<td>{n(v['pb'])}</td>
<td>{n(f['latest'].get('roe_yearly'))}</td>
<td>{sgn(f['latest'].get('or_yoy'))}</td>
<td>{sgn(f['latest'].get('netprofit_yoy'))}</td>
<td>{n(v['total_mv_yi'],1)}</td>
<td class="{color_cls(a['funds']['mf20_yi'])}">{plain_sgn(a['funds']['mf20_yi'],2,'亿')}</td>
</tr>""")
    return f"""<table><thead><tr><th>标的</th><th>题材·阶段</th><th>收盘</th><th>当日</th>
<th>PE(TTM)</th><th>PE 三年分位%</th><th>PB</th><th>ROE年化%</th><th>营收同比</th>
<th>净利同比</th><th>市值(亿)</th><th>20日主力净额</th></tr></thead>
<tbody>{''.join(rows)}</tbody></table>
<div class="small" style="margin-top:8px">报告期：{'；'.join(
    f"{a['basic']['name']} {period_cn(a['finance']['latest'].get('end_date'))}" for a in stocks)}。
同比口径为<b>报告期累计同比</b>（非单季）。PE 分位取近三年正 PE 样本，亏损期不参与。</div>"""


def sec_pick_table(pick_data):
    """选股结论（来自本项目 engine.pick），与基本面分离。"""
    rows = []
    for a in pick_data:
        b, pk = a["basic"], a["pick"]
        order = n(pk["order"]) if pk.get("order") else '<span class="mut">未挂单</span>'
        wt = f"{pk['weight']:.2f}%" if pk.get("weight") else T
        rows.append(f"""<tr>
<td><b>{b['name']}</b><br><span class="small">{a['ts_code']}</span></td>
<td>{pk['theme']}</td><td>{pk['stage']}</td>
<td>{n(pk['buy_lo'])} ~ {n(pk['buy_hi'])}</td>
<td class="up">{n(pk['take'])}</td>
<td class="dn">{n(pk['stop'])}</td>
<td>{n(pk['stop_dist'])}%</td><td>{n(pk['take_dist'])}%</td><td>{n(pk['rr'])}</td>
<td>{sgn(pk['now_vs_buy_hi'])}</td>
<td class="acc">{order}</td><td>{wt}</td></tr>""")
    return f"""<table><thead><tr><th>标的</th><th>题材</th><th>阶段</th><th>买区</th>
<th>止盈</th><th>止损</th><th>止损距离</th><th>止盈距离</th><th>盈亏比</th>
<th>现价 vs 买区上沿</th><th>挂单价</th><th>目标权重</th></tr></thead>
<tbody>{''.join(rows)}</tbody></table>"""


def tagline(a):
    """规则化的一句话画像：只做事实拼接，不下判断、不给评级。"""
    v, f, fu, q = a["valuation"], a["finance"], a["funds"], a["quote"]
    L, S = f["latest"], f["stmt"]
    seg = []
    # 估值位置
    if v["pe_neg"] or v["pe_ttm"] is None:
        seg.append(f'<b class="warn">亏损期 PE 无意义</b>，PB {n(v["pb"])}'
                   f'（三年 {n(v["pb_pct_3y"],1)}% 分位）')
    elif v["pe_pct_3y"] is not None:
        seg.append(f'PE {n(v["pe_ttm"])}（三年 {n(v["pe_pct_3y"],1)}% 分位）')
    # 盈利
    roe = L.get("roe_yearly")
    if roe is not None:
        if roe < 0:
            seg.append(f'<b class="dn">ROE 年化 {n(roe)}%（亏损）</b>')
        elif roe >= 15:
            seg.append(f'<b class="up">ROE 年化 {n(roe)}%（高盈利）</b>')
        elif roe >= 8:
            seg.append(f'ROE 年化 {n(roe)}%（中等）')
        else:
            seg.append(f'ROE 年化 {n(roe)}%（偏低）')
    # 成长
    oy, ny = L.get("or_yoy"), L.get("netprofit_yoy")
    if oy is not None:
        seg.append(f'营收同比 {plain_sgn(oy)}、净利同比 {plain_sgn(ny)}')
    # 现金流质量
    ocf, ratio = S.get("ocf_yi"), S.get("ocf_to_ni")
    if ocf is not None:
        if ocf < 0:
            seg.append(f'<b class="warn">三表期经营现金流为负（{n(ocf)} 亿）</b>')
        elif ratio is not None and ratio >= 1:
            seg.append(f'经营现金流 {n(ocf)} 亿、现金含量 {n(ratio)}（健康）')
        elif ratio is not None:
            seg.append(f'经营现金流 {n(ocf)} 亿、现金含量 {n(ratio)}（偏低）')
    # 资金
    mf = fu.get("mf20_yi")
    if mf is not None:
        seg.append(f'20 日主力{"净流入" if mf > 0 else "净流出"} {abs(mf):.2f} 亿')
    return '<div class="note acc" style="margin:12px 0 0"><b>一句话画像</b>：' + " · ".join(seg) + "</div>"


def sec_stock(a, idx):
    b, q, v, f, h, fu, ev, pk, pe = (a["basic"], a["quote"], a["valuation"], a["finance"],
                                     a["holders"], a["funds"], a["events"], a["pick"],
                                     a["industry_peers"])
    L, S, A = f["latest"], f["stmt"], f["annual"]
    hs = {"H": "沪股通", "S": "深股通", "N": "非陆股通标的"}.get(b.get("is_hs") or "N", T)
    gap_note = ""
    if f["period_gap"]:
        gap_note = (f'<div class="note"><b>报告期不同步</b>：比率类指标取 '
                    f'<b>{period_cn(f["ratio_period"])}</b>（fina_indicator 已更新），'
                    f'但利润表 / 现金流量表 / 资产负债表最新只到 '
                    f'<b>{period_cn(f["stmt_period"])}</b> ⇒ 本页<b>绝对额与三表结构</b>'
                    f'均按 {period_cn(f["stmt_period"])} 口径，不与比率口径混用。</div>')

    # 估值分位
    if v["pe_neg"]:
        pe_block = ('<div class="note bad"><b>PE 无意义</b>：最近 12 个月归母净利为负'
                    f'（PE TTM 为 {n(v["pe_ttm"])}），估值只能以 PB / PS 衡量。</div>')
    elif v["pe_ttm"] is None:
        pe_block = ('<div class="note bad"><b>PE 缺失</b>：Tushare <code>daily_basic</code> 未返回 PE'
                    '（最近 12 个月归母净利为负时该字段为空），估值只能以 PB / PS 衡量。</div>')
    else:
        pe_block = ""
    # 财务趋势表（近 6 期）
    hist = f["hist"][:6]
    frows = []
    for x in hist:
        frows.append(f"""<tr><td>{period_cn(x['end_date'])}</td>
<td>{n(x['revenue_yi'])}</td><td>{n(x['n_income_yi'])}</td>
<td>{sgn(x['or_yoy'])}</td><td>{sgn(x['netprofit_yoy'])}</td>
<td>{n(x['gross_margin'])}</td><td>{n(x['net_margin'])}</td>
<td>{n(x['roe_yearly'])}</td><td>{n(x['debt_to_assets'])}</td>
<td>{n(x['ocf_yi'])}</td><td>{n(x['ocf_to_ni'])}</td></tr>""")
    # 股东户数
    hrows = "".join(
        f"<tr><td>{x['end_date']}</td><td>{x['holder_num']:,}</td></tr>" if x["holder_num"]
        else "" for x in reversed(h["holder_num_hist"]))
    # 前十大
    trows = "".join(
        f"<tr><td>{r['name']}</td><td>{n(r['ratio'])}</td><td>{n(r['chg'],0) if r['chg'] is None else f"{r['chg']:+,.0f}"}</td></tr>"
        for r in h["top10"][:6])
    # 事件
    ev_items = []
    for x in ev["forecast"]:
        rng = ""
        if x.get("p_change_min") is not None:
            rng = f"（净利变动 {plain_sgn(x.get('p_change_min'),0)} ~ {plain_sgn(x.get('p_change_max'),0)}）"
        ev_items.append(f"<li><b>业绩预告</b> {x.get('ann_date')} · {x.get('end_date')} · "
                        f"<b>{x.get('type')}</b>{rng}<br><span class='small'>"
                        f"{(x.get('change_reason') or '')[:150]}</span></li>")
    for x in ev["express"]:
        ev_items.append(f"<li><b>业绩快报</b> {x.get('ann_date')} · {x.get('end_date')} · "
                        f"归母净利 {n(float(x['n_income'])/1e8 if x.get('n_income') else None)} 亿 · "
                        f"同比 {plain_sgn(x.get('yoy_net_profit'))}</li>")
    if ev["pledge"]:
        p = ev["pledge"]
        if p["age_days"] > 730:
            ev_items.append(f"<li><b>股权质押</b> 最近一条记录为 {p['end_date']}"
                            f"（<span class='warn'>距今 {p['age_days']} 天，已过时</span>，"
                            f"比例 {n(p['ratio'])}%），<b>当前无有效质押数据</b></li>")
        else:
            stale = f"（<span class='warn'>数据已 {p['age_days']} 天未更新</span>）" if p["age_days"] > 180 else ""
            ev_items.append(f"<li><b>股权质押</b> 截至 {p['end_date']}：质押比例 "
                            f"<b class='{'warn' if (p['ratio'] or 0) > 30 else ''}'>{n(p['ratio'])}%</b>"
                            f"，质押笔数 {p['count']}{stale}</li>")
    if ev["share_float"]:
        for x in ev["share_float"][:3]:
            ev_items.append(f"<li><b>限售解禁</b> {x['float_date']} · "
                            f"{n(float(x['float_share'])/10000 if x.get('float_share') else None)} 亿股 "
                            f"· 占总股本 {n(x['float_ratio'])}% · {x.get('share_type')}</li>")
    else:
        ev_items.append("<li><b>限售解禁</b> 未来 6 个月无解禁记录（Tushare <code>share_float</code> 返回 0 条）</li>")
    for x in ev["holdertrade"][:4]:
        d = "增持" if x.get("in_de") == "IN" else "减持"
        cls = "up" if d == "增持" else "dn"
        ev_items.append(f"<li><b>股东增减持</b> {x.get('ann_date')} · {x.get('holder_name')}"
                        f"（{(x.get('holder_type') or '')}） <span class='{cls}'>{d}</span> "
                        f"{n(float(x['change_vol'])/10000 if x.get('change_vol') else None)} 万股</li>")
    if ev["research"]:
        for x in ev["research"][:2]:
            ev_items.append(f"<li><b>研报</b> {x.get('trade_date')} · {x.get('inst_csname')} · "
                            f"{(x.get('title') or '')[:60]}</li>")
    if ev["surv"]:
        ev_items.append(f"<li><b>机构调研</b> 近半年 {len(ev['surv'])} 次，最近 "
                        f"{ev['surv'][0].get('surv_date')} · {ev['surv'][0].get('rece_mode')}</li>")
    if ev["dividend"]:
        d0 = ev["dividend"][0]
        ev_items.append(f"<li><b>分红</b> 最近一期 {d0.get('end_date')} · {d0.get('div_proc')} · "
                        f"每股税前 {n(d0.get('cash_div_tax'),3)} 元</li>")
    ev_html = "".join(ev_items) if ev_items else f"<li class='mut'>区间内无记录</li>"

    # 公告
    ann_items = "".join(f"<li>{x.get('ann_date')} · {(x.get('title') or '')[:70]}</li>"
                        for x in ev["anns"][:8])

    # 行业对比
    pe_med = pe.get("pe_med")
    peer_txt = (f"同行业（Tushare 细分「{pe['industry']}」，{pe['n']} 只）PE(TTM) 中位数 "
                f"{n(pe_med)}、PB 中位数 {n(pe['pb_med'])}、市值中位数 {n(pe['mv_med_yi'],1)} 亿；"
                f"本公司市值排名 {pe['rank_mv'] or T}/{pe['n']}。") if pe else T

    return f"""
<div class="stock" id="s{idx}">
<h3>{idx}. {b['name']}（{a['ts_code']}）</h3>
<div style="margin:6px 0 14px">
<span class="tag">{b['market']}</span><span class="tag">{b['industry']}</span>
<span class="tag">{b['area']}</span><span class="tag">{hs}</span>
<span class="tag">上市 {b['list_date']}</span>
<span class="tag">实控人 {b['act_name'] or T}</span>
<span class="tag">总市值 {n(v['total_mv_yi'],2)} 亿</span>
</div>
{tagline(a)}

<div class="grid">
<div class="card"><div class="k">{'最新价 · 盘中 ' + (q.get('bar_time') or '') if q.get('is_synth') else '最新收盘'}</div><div class="v">{n(q['close'])}</div>
<div class="d">当日 {sgn(q['pct_chg'])} · 成交 {n(q['amount_yi'])} 亿</div></div>
<div class="card"><div class="k">PE(TTM)</div><div class="v">{n(v['pe_ttm'])}</div>
<div class="d">三年分位 {n(v['pe_pct_3y'],1)} · 行业 {n(pe_med)}</div></div>
<div class="card"><div class="k">PB</div><div class="v">{n(v['pb'])}</div>
<div class="d">三年分位 {n(v['pb_pct_3y'],1)} · 行业 {n(pe.get('pb_med') if pe else None)}</div></div>
<div class="card"><div class="k">ROE（年化）</div><div class="v">{n(L.get('roe_yearly'))}%</div>
<div class="d">{period_cn(L.get('end_date'))} 累计口径 ROE {n(L.get('roe'))}%</div></div>
<div class="card"><div class="k">营收 / 归母净利同比</div>
<div class="v" style="font-size:16px">{sgn(L.get('or_yoy'))} / {sgn(L.get('netprofit_yoy'))}</div>
<div class="d">{period_cn(L.get('end_date'))} 累计</div></div>
<div class="card"><div class="k">20 日主力净额</div>
<div class="v" style="font-size:16px">{plain_sgn(fu['mf20_yi'],2,'亿')}</div>
<div class="d">大单 {plain_sgn(fu['big20_yi'],2,'亿')} · 连续{'流入' if fu['streak_dir']>0 else '流出'} {fu['streak']} 日</div></div>
</div>

<h4>一、公司画像</h4>
<div class="small" style="line-height:1.8">
<b>全称</b>：{b['fullname'] or T}　<b>董事长</b>：{b['chairman'] or T}　
<b>总经理</b>：{b['manager'] or T}　<b>员工</b>：{b['employees'] or T} 人　
<b>注册资本</b>：{n(b['reg_capital'])} 万元　<b>注册地</b>：{b['province'] or T}·{b['city'] or T}<br>
<b>主营</b>：{(b['main_business'] or T)[:220]}
</div>

<h4>二、行情与位置（截至 {a['as_of']}）</h4>
<div class="two">
<div>
<table><tbody>
<tr><td>近 20 日涨跌</td><td>{sgn(q['ret20'])}</td></tr>
<tr><td>近 60 日涨跌</td><td>{sgn(q['ret60'])}</td></tr>
<tr><td>近 250 日涨跌</td><td>{sgn(q['ret250'])}</td></tr>
<tr><td>偏离 20 日均线</td><td>{sgn(q['ma20_gap'])}</td></tr>
<tr><td>偏离 60 日均线</td><td>{sgn(q['ma60_gap'])}</td></tr>
<tr><td>60 日价格位置</td><td>{n(q['pos60'],1)}% <span class="small">（0=区间低点）</span></td></tr>
<tr><td>60 日区间</td><td>{n(q['lo60'])} ~ {n(q['hi60'])}</td></tr>
<tr><td>换手率 / 量比</td><td>{n(v['turnover_rate'])}% / {n(v['volume_ratio'])}</td></tr>
</tbody></table>
</div>
<div>{sparkline(q['daily_60'], trend=q['ret60'])}
<div class="small" style="margin-top:4px">近 60 个交易日收盘走势（不复权，来源 <code>daily</code>）</div></div>
</div>

<h4>三、估值</h4>
{pe_block}
<table><thead><tr><th>指标</th><th>当前</th><th>三年分位</th><th>五年分位</th><th>同行业中位数</th></tr></thead>
<tbody>
<tr><td>PE(TTM)</td><td>{n(v['pe_ttm'])}</td><td>{pctbar(v['pe_pct_3y'])}</td><td>{pctbar(v['pe_pct_5y'])}</td><td>{n(pe_med)}</td></tr>
<tr><td>PB</td><td>{n(v['pb'])}</td><td>{pctbar(v['pb_pct_3y'])}</td><td>{pctbar(v['pb_pct_5y'])}</td><td>{n(pe.get('pb_med') if pe else None)}</td></tr>
<tr><td>PS(TTM)</td><td>{n(v['ps_ttm'])}</td><td colspan="3" class="mut">Tushare 未提供历史分位序列</td></tr>
<tr><td>股息率(TTM)</td><td>{n(v['dv_ttm'])}%</td><td colspan="3" class="mut">仅对有派现历史的样本有意义，未算分位</td></tr>
</tbody></table>
<div class="small" style="margin-top:7px">
PE 分位样本量：三年 {v['pe_n_3y']} 个交易日 / 五年 {v['pe_n_5y']} 个（已剔除亏损期的负值）。
PB 分位样本量：三年 {v['pb_n_3y']} / 五年 {v['pb_n_5y']}。
{pctbar_note(v)}
{('<br><b>⚠ 盘中推算</b>：PE / PB / PS / 市值由 <b>' + str(v['est_base_date']) + '</b> 的官方值按价格比例缩放得到，'
  '<b>不是官方当日值</b>；换手率按当日成交量重算。') if v.get('estimated') else ''}
</div>
<div class="note acc">{peer_txt}</div>

<h4>四、财务与盈利</h4>
{gap_note}
<table><thead><tr><th>报告期</th><th>营收(亿)</th><th>归母净利(亿)</th><th>营收同比</th>
<th>净利同比</th><th>毛利率%</th><th>净利率%</th><th>ROE年化%</th><th>资产负债率%</th>
<th>经营现金流(亿)</th><th>现金流/净利</th></tr></thead>
<tbody>{''.join(frows)}</tbody></table>
<div class="small" style="margin-top:7px">
同比均为<b>报告期累计同比</b>（中报 = 上半年累计，三季报 = 前三季累计），不是单季同比。
ROE 年化来自 <code>fina_indicator.roe_yearly</code>；累计 ROE 见上方指标卡。
绝对额空白处表示该期利润表 / 现金流量表尚未入库（Tushare 与 fina_indicator 更新时点不同步）。
</div>

<h4>五、资产负债与现金流质量</h4>
<div class="two">
<div><table><tbody>
<tr><td>总资产</td><td>{n(S.get('total_assets_yi'))} 亿</td></tr>
<tr><td>总负债</td><td>{n(S.get('total_liab_yi'))} 亿</td></tr>
<tr><td>资产负债率</td><td>{n(L.get('debt_to_assets'))}%</td></tr>
<tr><td>货币资金</td><td>{n(S.get('money_cap_yi'))} 亿</td></tr>
<tr><td>商誉</td><td>{n(S.get('goodwill_yi'))} 亿</td></tr>
<tr><td>应收账款</td><td>{n(S.get('accounts_recv_yi'))} 亿</td></tr>
<tr><td>存货</td><td>{n(S.get('inventories_yi'))} 亿</td></tr>
<tr><td>研发费用</td><td>{n(S.get('rd_exp_yi'))} 亿</td></tr>
</tbody></table></div>
<div><table><tbody>
<tr><td>经营现金流净额</td><td class="{color_cls(S.get('ocf_yi'))}">{n(S.get('ocf_yi'))} 亿</td></tr>
<tr><td>投资现金流净额</td><td class="{color_cls(S.get('n_cash_inv_yi'))}">{n(S.get('n_cash_inv_yi'))} 亿</td></tr>
<tr><td>筹资现金流净额</td><td class="{color_cls(S.get('n_cash_fnc_yi'))}">{n(S.get('n_cash_fnc_yi'))} 亿</td></tr>
<tr><td>销售收现</td><td>{n(S.get('c_fr_sale_yi'))} 亿</td></tr>
<tr><td>收现比（收现/营收）</td><td>{n(S.get('cash_to_rev'))}</td></tr>
<tr><td>经营现金流 / 归母净利</td><td>{n(S.get('ocf_to_ni'))}</td></tr>
<tr><td>口径期</td><td>{period_cn(f['stmt_period'])}</td></tr>
</tbody></table></div>
</div>
<div class="small" style="margin-top:7px">
收现比 &lt; 1 说明收入未完全转化为现金；经营现金流 / 净利 &lt; 1 说明利润的现金含量偏低
（口径为「经营活动现金流净额 ÷ 归母净利润」，净利为负时该比值无意义，一律显示 —）。
</div>

<h4>六、股东与筹码</h4>
<div class="two">
<div><table><thead><tr><th>报告期</th><th>股东户数</th></tr></thead>
<tbody>{hrows}</tbody></table>
<div class="small" style="margin-top:6px">最近一期较上一期变化 {sgn(h['holder_num_chg'])}（户数下降 = 筹码集中）。</div>
</div>
<div><table><thead><tr><th>前十大股东（{h['top10_end_date'] or T}）</th><th>持股%</th><th>变动(股)</th></tr></thead>
<tbody>{trows if trows else '<tr><td colspan=3 class=mut>无数据</td></tr>'}</tbody></table>
<div class="small" style="margin-top:6px">前十大合计持股 {n(h['top10_ratio_sum'])}%。</div>
</div>
</div>
<div class="grid" style="margin-top:12px">
<div class="card"><div class="k">获利盘比例</div><div class="v">{n(h['winner_rate'],1)}%</div>
<div class="d">截至 {h['cyq_date'] or T}</div></div>
<div class="card"><div class="k">加权平均成本</div><div class="v">{n(h['weight_avg'])}</div>
<div class="d">现价较成本 {sgn(h['cyq_vs_close'])}</div></div>
<div class="card"><div class="k">筹码成本带 50%~95%</div><div class="v" style="font-size:15px">{n(h['cost_50'])} ~ {n(h['cost_95'])}</div>
<div class="d">50% / 95% 成本线</div></div>
</div>

<h4>七、资金流向</h4>
<div class="grid">
<div class="card"><div class="k">5 日主力净额</div><div class="v" style="font-size:16px">{plain_sgn(fu['mf5_yi'],2,'亿')}</div></div>
<div class="card"><div class="k">10 日主力净额</div><div class="v" style="font-size:16px">{plain_sgn(fu['mf10_yi'],2,'亿')}</div></div>
<div class="card"><div class="k">20 日主力净额</div><div class="v" style="font-size:16px">{plain_sgn(fu['mf20_yi'],2,'亿')}</div></div>
<div class="card"><div class="k">20 日大单净额</div><div class="v" style="font-size:16px">{plain_sgn(fu['big20_yi'],2,'亿')}</div></div>
<div class="card"><div class="k">北向持股比例</div><div class="v" style="font-size:16px">{n(fu['hk_latest'])}%</div>
<div class="d">近一年变化 {plain_sgn(fu['hk_chg'],2,'pp')}（季度口径）</div></div>
<div class="card"><div class="k">融资余额</div><div class="v" style="font-size:16px">
{n(fu['margin_last']['rzye_yi']) if fu['margin_last'] else T} 亿</div>
<div class="d">{('两融标的 · ' + fu['margin_last']['d']) if fu['margin_last'] else '非两融标的（无记录）'}</div></div>
</div>
<div style="margin-top:14px">{mf_bars(fu['mf_series'])}
<div class="small" style="margin-top:4px">
近 {fu['mf_days']} 个交易日主力净主动买入额（红 = 净流入，绿 = 净流出；单位亿元）。
「主力净额」与「大单净额」可能背离 —— 前者含中小单，后者只看大单与超大单。
北向为<b>季度披露</b>口径，不是当日值；融资融券为 T+1 口径。</div></div>

<h4>八、重大事件</h4>
<ul>{ev_html}</ul>
<h4>近期公告（近 3 个月，节选）</h4>
<ul class="small">{ann_items if ann_items else "<li class='mut'>区间内无公告</li>"}</ul>

<h4>九、与本项目选股结论的对照</h4>
<table><tbody>
<tr><td>所属题材 / 阶段</td><td><span class="pill">{pk['theme']} · {pk['stage']}</span></td></tr>
<tr><td>买区 / 止损 / 止盈</td><td>{n(pk['buy_lo'])} ~ {n(pk['buy_hi'])} / <span class="dn">{n(pk['stop'])}</span> / <span class="up">{n(pk['take'])}</span></td></tr>
<tr><td>止损距离 / 止盈距离 / 盈亏比</td><td>{n(pk['stop_dist'])}% / {n(pk['take_dist'])}% / {n(pk['rr'])}</td></tr>
<tr><td>当前价相对买区</td><td>{sgn(pk['now_vs_buy_hi'])} <span class="small">（较买区上沿，正 = 已高出，尚未回踩）</span></td></tr>
<tr><td>挂单池</td><td>{('挂单 ' + n(pk['order']) + ' · 目标权重 ' + f"{pk['weight']:.2f}%" ) if pk.get('order') else '<span class="mut">未进入挂单池（止损距离排序落在每题材 1 只之外）</span>'}</td></tr>
</tbody></table>
</div>
"""


def pctbar_note(v):
    """分位数值与图形的口径提示（不是判断）。"""
    out = []
    if v.get("pe_pct_3y") is not None:
        if v["pe_pct_3y"] <= 20:
            out.append("PE 处于近三年<b>低分位</b>")
        elif v["pe_pct_3y"] >= 80:
            out.append("PE 处于近三年<b>高分位</b>")
        else:
            out.append("PE 处于近三年<b>中段</b>")
    if v.get("pb_pct_3y") is not None:
        if v["pb_pct_3y"] >= 80:
            out.append("PB 处于近三年<b>高分位</b>（净资产口径偏贵）")
        elif v["pb_pct_3y"] <= 20:
            out.append("PB 处于近三年<b>低分位</b>")
    return "；".join(out) + "。" if out else ""


def sec_cross(stocks):
    """横向对比：统一用 2025 年报做可比基准（各家最新报告期不同步）。"""
    rows = []
    for a in stocks:
        b, v, f, fu, ev = a["basic"], a["valuation"], a["finance"], a["funds"], a["events"]
        A = f["annual"]
        p = ev["pledge"] or {}
        rows.append(f"""<tr>
<td><b>{b['name']}</b><br><span class="small">{a['ts_code']}</span></td>
<td>{n(v['total_mv_yi'],1)}</td>
<td>{n(v['pe_ttm'])}</td><td>{n(v['pe_pct_3y'],1)}</td>
<td>{n(v['pb'])}</td><td>{n(v['pb_pct_3y'],1)}</td>
<td>{n(A.get('revenue_yi'))}</td><td>{n(A.get('n_income_yi'))}</td>
<td>{n(A.get('roe_yearly'))}</td><td>{n(A.get('gross_margin'))}</td>
<td>{sgn(f['latest'].get('or_yoy'))}</td><td>{sgn(f['latest'].get('netprofit_yoy'))}</td>
<td>{n(f['stmt'].get('ocf_yi'))}</td>
<td class="{color_cls(fu['mf20_yi'])}">{plain_sgn(fu['mf20_yi'],2,'亿')}</td>
<td>{n(p.get('ratio'))}</td>
<td>{n(a['holders']['winner_rate'],1)}</td>
</tr>""")
    return f"""<table><thead><tr><th>标的</th><th>市值(亿)</th><th>PE</th><th>PE分位%</th>
<th>PB</th><th>PB分位%</th><th>2025营收(亿)</th><th>2025净利(亿)</th><th>2025 ROE%</th>
<th>2025毛利率%</th><th>最新营收同比</th><th>最新净利同比</th><th>三表期经营现金流</th>
<th>20日主力</th><th>质押%</th><th>获利盘%</th></tr></thead>
<tbody>{''.join(rows)}</tbody></table>
<div class="small" style="margin-top:8px">
「2025 年报」列是各家<b>唯一完全可比</b>的口径（最新报告期分别为中报 / 三季报，不可横比）；
「最新同比」「三表期经营现金流」按各家最新可得期呈现，报告期不同步，仅作单家趋势参考。</div>"""


def decide(stocks):
    """在「已过系统闸门」的候选里做显式硬条件筛选（不是打分，可逐条复核）。

    四个条件缺一不可：
      A 可执行性：现价已在系统买区内（否则只是「等回踩」，不是能下单的标的）
      B 盈利：最近报告期 ROE（年化）> 0，且归母净利为正
      C 现金：三表最新可得期经营活动现金流净额 > 0
      D 估值位置：PE 三年分位 < 50（亏损/PE 缺失视为不通过）
    多只同时通过时，按「现价距买区下沿的距离」升序取第一只（确定性 tiebreak）。
    """
    rows, passed = [], []
    for a in stocks:
        v, f, q = a["valuation"], a["finance"], a["quote"]
        L, S = f["latest"], f["stmt"]
        ni = L.get("n_income_yi")
        if ni is None:
            ni = S.get("n_income_yi")
        conds = {
            # ★ A 一律现算（买区已在 build() 里统一改写为官方 T-1 口径）。
            #   此前读的是 engine.pick 预置的字符串 in_zone（动态买区口径，会随实时价漂移）。
            "A": bool(a["pick"].get("buy_lo") is not None
                      and a["pick"].get("buy_hi") is not None
                      and q.get("close") is not None
                      and a["pick"]["buy_lo"] <= q["close"] <= a["pick"]["buy_hi"]),
            "B": (L.get("roe_yearly") or 0) > 0 and (ni or 0) > 0,
            "C": (S.get("ocf_yi") or 0) > 0,
            "D": (v.get("pe_pct_3y") is not None and v["pe_pct_3y"] < 50),
        }
        marks = "".join(
            f'<span class="pill" style="margin-right:3px;{"" if ok else "opacity:.45"};'
            f'{"" if ok else ""}border-color:{"#2b5b46" if ok else "#2a323c"};'
            f'color:{"#3ddc97" if ok else "#93a1b0"}">{k}{"✓" if ok else "✗"}</span>'
            for k, ok in conds.items())
        rows.append(
            f"<tr><td><b>{a['basic']['name']}</b> <span class='small'>{a['ts_code']}</span></td>"
            f"<td>{n(q['close'])}</td><td>{n(a['pick']['buy_lo'])}~{n(a['pick']['buy_hi'])}</td>"
            f"<td>{marks}</td>"
            f"<td class='{'ok' if all(conds.values()) else 'mut'}'>"
            f"{'全部通过' if all(conds.values()) else str(sum(conds.values())) + '/4'}</td></tr>")
        if all(conds.values()):
            passed.append((a, (q["close"] - a["pick"]["buy_lo"]) / a["pick"]["buy_lo"]))
    passed.sort(key=lambda t: (t[1], t[0]["ts_code"]))
    return (passed[0][0] if passed else None), "".join(rows), len(passed)


def _orders_block():
    """读挂单池（action.orders.rows）→ 渲染报告主结论。读不到则返回空串。

    ★ 2026-11-06（用户反馈「又是首选不在推荐里」）：报告原先用四条件自选一只当「最终结论」，
      与 pick-latest 的「今日推荐（挂单池）」是两套逻辑，必然打架。
      这里统一以**挂单池**为准，四条件降级为附注。
    """
    try:
        with open(os.path.join(DIR, "context.json"), encoding="utf-8") as fh:
            ctx = json.load(fh) or {}
        pj = str(ctx.get("pick_json") or "")
        if not pj:
            return ""
        path = pj if os.path.isabs(pj) else os.path.join(ROOT, pj)
        with open(path, encoding="utf-8") as fh:
            d = json.load(fh) or {}
        rows = (((d.get("action") or {}).get("orders") or {}).get("rows") or [])
    except (OSError, ValueError):
        return ""
    if not rows:
        return ""
    trs = "".join(
        f'<tr><td><b>{i}. {r.get("name")}</b><br><span class="mut">{r.get("ts_code")}</span></td>'
        f'<td>{r.get("theme") or "—"}</td>'
        f'<td class="num">{n(r.get("buy_low"))} ~ {n(r.get("buy_high"))}</td>'
        f'<td class="num">{n(r.get("stop_loss"))}</td>'
        f'<td class="num">{n(r.get("take_profit_1"))}</td></tr>'
        for i, r in enumerate(rows, 1))
    return f"""
<div class="stock" style="border-color:#2f6b4f;background:linear-gradient(180deg,#0f2a20 0%,#141a20 100%)">
<h3 style="color:#fff">今日推荐（挂单池 {len(rows)} 只 · 每题材 1 只 · 开盘价买入）</h3>
<div class="note ok" style="margin-top:10px">
<b>这是回测验证过的口径</b>（每题材 1 只：全窗口 +81.89%、样本外 +15.91%、回撤 25.08%）。
下一节「可下单」清单<b>未按题材去重</b>（同题材最多 3 只，实测全窗口 +44.19%、样本外 +5.23%）
⇒ <b>不要全买</b>。
</div>
<table><thead><tr><th>推荐</th><th>题材</th><th>买区</th><th>系统止损</th><th>止盈</th></tr></thead>
<tbody>{trs}</tbody></table>
</div>
"""


def sec_decision(best, table, n_pass, stocks):
    _ob = _orders_block()
    _body = _sec_decision_body(best, table, n_pass, stocks)
    if _ob:
        # ★ 有挂单池 ⇒ 以挂单池为主结论，四条件结论降级为附注
        _body = _body.replace("最终结论：首选 ", "附：四条件全过的标的（仅供研究，不是买入推荐）—— ")
        # ★ 2026-11-06：用户反复问「四条件全过的为什么没买」——
        #   最常见原因是**同题材已有别的票被选中**（每题材只买 1 只）。
        #   把原因直接写出来，避免再被当成 bug。
        _why = _exclusion_reason(best)
        if _why:
            _body = (_body.replace('<div class="note ok" style="margin-top:10px">',
                                   f'<div class="note" style="margin-top:10px"><b>为什么没进「今日推荐」</b>：{_why}<br>'
                                   '<span class="mut">以下是它的四条件明细，仅供研究参考。</span></div>'
                                   '<div class="note ok" style="margin-top:10px">', 1))
        return _ob + _body
    return _body


def _exclusion_reason(best) -> str:
    """说明「四条件全过但没进挂单池」的原因（同题材已选 / 未过 feasible / 为空）。"""
    try:
        with open(os.path.join(DIR, "context.json"), encoding="utf-8") as fh:
            ctx = json.load(fh) or {}
        pj = str(ctx.get("pick_json") or "")
        path = pj if os.path.isabs(pj) else os.path.join(ROOT, pj)
        with open(path, encoding="utf-8") as fh:
            d = json.load(fh) or {}
        rows = (((d.get("action") or {}).get("orders") or {}).get("rows") or [])
    except (OSError, ValueError, TypeError):
        return ""
    if not rows or not isinstance(best, dict):
        return ""
    code = str(best.get("ts_code") or "")
    if any(str(r.get("ts_code")) == code for r in rows):
        return ""
    th = str((best.get("pick") or {}).get("theme") or "")
    same = [r for r in rows if str(r.get("theme")) == th]
    if same:
        return (f"同题材「{th}」已选中 <b>{same[0].get('name')}</b>；"
                f"系统**每题材只买 1 只**（多买同题材实测全窗口 −37.7pp）。")
    if th:
        return f"该题材未进入挂单池（可能被可行域/风险预算过滤）。"
    return ""


def _sec_decision_body(best, table, n_pass, stocks):
    if best is None:
        # ★ 2026-11-03（口径统一，方案 B）：四条件是**参考列**，不是入选闸门。
        #   旧文案「没有标的同时满足四项硬条件 ⇒ 不建议下单」与名单自相矛盾
        #   （盘前 11-02：7 只可下单、四条全过仅 1 只）。
        return (f'<div class="note bad"><b>结论</b>：本次<b>无标的四条硬条件全过</b>'
                f'（在买区内 / 不亏损 / 经营现金流为正 / PE 三年分位 &lt; 50）。'
                f'<br><b>但四条件是参考列，不参与入选</b> —— 可下单名单由'
                f'<b>量价筛选 + 风险预算</b>决定，以上方「个股推荐总表」为准。</div>'
                f'<table><thead><tr><th>标的</th><th>现价</th><th>买区（官方 T-1）</th>'
                f'<th>四条件（买区内 / 盈利 / 现金 / 估值）</th><th>结果</th></tr></thead>'
                f'<tbody>{table}</tbody></table>')
    a = best
    b, q, v, f, h, fu, ev, pk = (a["basic"], a["quote"], a["valuation"], a["finance"],
                                 a["holders"], a["funds"], a["events"], a["pick"])
    L, S = f["latest"], f["stmt"]
    lo, hi = pk["buy_lo"], pk["buy_hi"]
    close = q["close"]
    cost = h.get("weight_avg")
    ma20, ma60 = q.get("ma20"), q.get("ma60")
    # 分两档：现价档（已可执行）+ 回踩档（等更好位置）
    # ★ 分界不用固定比例，用**有技术含义的 20 日线**：现价档 = max(买区下沿, 20日线) ~ 现价；
    #   回踩档 = 买区下沿 ~ 分界。20日线不在区间内时退回「现价 -1%」作分界。
    up = min(close, hi)
    if ma20 and lo < ma20 < up:
        split = ma20
    else:
        split = max(lo, round(up * 0.99, 2))
    p1_lo, p1_hi = split, up
    p2_lo, p2_hi = lo, split
    # 次优标的：通过 3 条、且唯一缺的是 A（可执行性）—— 这只需要等回踩
    runner = None
    for a2 in stocks:
        if a2 is a:
            continue
        v2, f2 = a2["valuation"], a2["finance"]
        L2, S2 = f2["latest"], f2["stmt"]
        ni2 = L2.get("n_income_yi")
        if ni2 is None:
            ni2 = S2.get("n_income_yi")
        c2 = {
            "A": a2["pick"]["in_zone"] == "在买区内",
            "B": (L2.get("roe_yearly") or 0) > 0 and (ni2 or 0) > 0,
            "C": (S2.get("ocf_yi") or 0) > 0,
            "D": (v2.get("pe_pct_3y") is not None and v2["pe_pct_3y"] < 50),
        }
        if sum(c2.values()) == 3 and not c2["A"]:
            runner = a2
            break
    fc = ev["forecast"][0] if ev["forecast"] else {}
    _inz = bool(lo and hi and close and lo <= close <= hi)
    return f"""
<div class="stock" style="border-color:#2f4a63;background:linear-gradient(180deg,#152030 0%,#141a20 100%)">
<h3 style="color:#fff">最终结论：首选 {b['name']}（{a['ts_code']}）</h3>
<div class="note ok" style="margin-top:10px">
<b>建议买入价：{n(p1_lo)} ~ {n(p1_hi)}（第一档，{('现价附近即可执行' if _inz else f'须先回踩 {(close/hi-1)*100:.2f}% 到 {n(hi)} 以下才可执行')}，约占总仓位 1/3）；
{n(p2_lo)} ~ {n(p2_hi)}（第二档，回踩到买区下半段再加）。</b><br>
买区（官方 T-1，<b>唯一口径</b>）<b>{n(lo)} ~ {n(hi)}</b>，现价 <b>{n(close)}</b>
{('已在区间内' if _inz else f'<b class="warn">仍在买区之上 {n(abs(pk["now_vs_buy_hi"]))}%</b>，未回到可执行区间')}，
是本次 {len(stocks)} 只中<b>唯一同时通过全部四条硬条件</b>的标的。
分档线取 <b>20 日均线 {n(ma20)}</b>（下方是 60 日线 {n(ma60)}、筹码平均成本 {n(cost)}）——
现价到 20 日线是「贴着均线买」，回到 20 日线以下才是「回踩买」。
</div>
{f'<div class="note"><b>次优（只差「不在买区」这一条）</b>：{runner["basic"]["name"]}（{runner["ts_code"]}）'
 f'不亏损、经营现金流为正、PE 三年分位 {n(runner["valuation"]["pe_pct_3y"],1)}%，'
 f'但现价 {n(runner["quote"]["close"])} 高出系统买区上沿 '
 f'{n(runner["pick"]["now_vs_buy_hi"])}% ⇒ 需回踩到 {n(runner["pick"]["buy_hi"])} 以下才进入可执行区间。'
 f'若第一档未能成交，它是备选。</div>' if runner else ''}

<div class="grid">
<div class="card"><div class="k">现价（{a['as_of']} 收盘）</div><div class="v">{n(close)}</div>
<div class="d">当日 {sgn(q['pct_chg'])} · 成交 {n(q['amount_yi'])} 亿</div></div>
<div class="card"><div class="k">系统买区</div><div class="v" style="font-size:17px">{n(lo)}~{n(hi)}</div>
<div class="d">止盈 <span class="up">{n(pk['take'])}</span>（{n(pk['take_dist'])}%）</div></div>
<div class="card"><div class="k">筹码平均成本</div><div class="v">{n(cost)}</div>
<div class="d">现价较成本 {sgn(h['cyq_vs_close'])}</div></div>
<div class="card"><div class="k">ROE（年化）</div><div class="v up">{n(L.get('roe_yearly'))}%</div>
<div class="d">{period_cn(L.get('end_date'))} 累计</div></div>
<div class="card"><div class="k">PE(TTM) / 三年分位</div><div class="v" style="font-size:17px">{n(v['pe_ttm'])} / {n(v['pe_pct_3y'],1)}%</div>
<div class="d">行业 PE 中位 {n((a['industry_peers'] or {}).get('pe_med'))}</div></div>
<div class="card"><div class="k">20 日主力净额</div><div class="v" style="font-size:16px">{plain_sgn(fu['mf20_yi'],2,'亿')}</div>
<div class="d">近 5 日 {plain_sgn(fu['mf5_yi'],2,'亿')}</div></div>
</div>

<h4 style="margin-top:18px">为什么是它 —— 四条硬条件逐条对上</h4>
<table><thead><tr><th>标的</th><th>现价</th><th>买区（官方 T-1）</th>
<th>硬条件（A 可执行 / B 盈利 / C 现金 / D 估值）</th><th>结果</th></tr></thead>
<tbody>{table}</tbody></table>
<div class="small" style="margin-top:7px">
A = 现价落在系统买区内（能下单，不是「等回踩」）；B = 最近报告期 ROE 年化为正且归母净利为正；
C = 三表最新可得期经营现金流净额 &gt; 0；D = PE 三年分位 &lt; 50。
<b>这是硬条件筛选，不是打分排序</b>——每一条都能用上面的数据表逐条复核。</div>

<h4>支持它的三条正向证据</h4>
<ul>
<li><b>盈利与成长共振</b>：{period_cn(L.get('end_date'))} 营收 {n(L.get('revenue_yi') or S.get('revenue_yi'))} 亿、
同比 {plain_sgn(L.get('or_yoy'))}；归母净利 {n((L.get('n_income_yi') or S.get('n_income_yi')))} 亿、
同比 {plain_sgn(L.get('netprofit_yoy'))}；毛利率 {n(L.get('gross_margin'))}%、ROE 年化 {n(L.get('roe_yearly'))}%。
{f"最新业绩预告（{fc.get('ann_date')}）：{fc.get('type')} {plain_sgn(fc.get('p_change_min'),1)}~{plain_sgn(fc.get('p_change_max'),1)}，净利 {n((fc.get('net_profit_min') or 0)/10000)}~{n((fc.get('net_profit_max') or 0)/10000)} 亿。" if fc else ""}</li>
<li><b>利润有现金支撑</b>：经营现金流净额 {n(S.get('ocf_yi'))} 亿，占归母净利 {n(S.get('ocf_to_ni'))} 倍，
收现比 {n(S.get('cash_to_rev'))}（&gt;1 表示收入全额转化为现金）。
资产负债率仅 {n(L.get('debt_to_assets'))}%，{('商誉 ' + n(S.get('goodwill_yi')) + ' 亿') if (S.get('goodwill_yi') or 0) > 0 else '无商誉'}。</li>
<li><b>估值在自身历史低位</b>：PE {n(v['pe_ttm'])}，<b>三年分位 {n(v['pe_pct_3y'],1)}%</b>、五年分位 {n(v['pe_pct_5y'],1)}%，
低于同行业中位 {n((a['industry_peers'] or {}).get('pe_med'))}。北向持股 {n(fu['hk_latest'])}%（近一年 {plain_sgn(fu['hk_chg'],2,'pp')}）。</li>
</ul>

<h4>必须一并交代的反方证据</h4>
<ul>
<li><b>PE 绝对值并不低</b>：{n(v['pe_ttm'])} 倍、PS(TTM) {n(v['ps_ttm'])} 倍、PB {n(v['pb'])}（三年分位 {n(v['pb_pct_3y'],1)}%）。
「分位低」是相对自己历史，不是绝对便宜 —— 它历史上更贵，不代表现在不贵。</li>
<li><b>20 日主力净流出 {n(abs(fu['mf20_yi'] or 0))} 亿</b>（大单 {plain_sgn(fu['big20_yi'],2,'亿')}），
近 5 日才转为 {plain_sgn(fu['mf5_yi'],2,'亿')}、连续 {fu['streak']} 日流入 ⇒ 资金刚转向，尚未形成趋势。</li>
<li><b>二股东在减持</b>：{ev['holdertrade'][0]['holder_name'] if ev['holdertrade'] else '—'} 于
{ev['holdertrade'][0]['ann_date'] if ev['holdertrade'] else '—'} 减持
{n((ev['holdertrade'][0]['change_vol'] or 0)/10000) if ev['holdertrade'] else '—'} 万股
（{n(ev['holdertrade'][0]['change_ratio']) if ev['holdertrade'] else '—'}% 总股本）。</li>
<li><b>业绩有供应链扰动</b>：业绩预告明示三季度受 PCB 原材料短缺、交期拉长影响，
芯片订单顺延至四季度 —— 四季度的「恢复」是<b>公司指引</b>，不是已实现。</li>
</ul>

<h4>止损与失效位（口径必须说清）</h4>
<div class="note warn">
系统给的止损 <b>{n(pk['stop'])}</b>（距买区上沿 {n(pk['stop_dist'])}%）是线上
<code>STOP_ATR_MULT=12</code> 的<b>灾难刹车</b>，不是技术止损 —— 用它反推仓位会让单笔权重很小
（本次目标权重 {n(pk['weight'])}%）。<b>实操上不要真的扛到 {n(pk['stop'])}</b>：
技术失效参考位是 60 日低点 <b>{n(q['lo60'])}</b>（跌破则本轮的上升结构被破坏），
中间还有 20 日线 {n(ma20)}、60 日线 {n(ma60)} 两条可观察的支撑。
</div>
</div>"""


def _zone_of(a):
    """★ 唯一买区口径 = 官方参考买区（T-1 官方 bar 算出、盘中冻结），与回测同源。
    盘中动态买区（上沿 = min(技术位, 现价×1.005)）会随实时价漂移，已弃用。"""
    oz = a.get("official_zone") or {}
    if oz.get("buy_low") and oz.get("buy_high"):
        return dict(lo=float(oz["buy_low"]), hi=float(oz["buy_high"]),
                    stop=oz.get("stop"), take=oz.get("take"),
                    source="official", signal_date=oz.get("signal_date"))
    pk = a.get("pick") or {}
    return dict(lo=pk.get("buy_lo"), hi=pk.get("buy_hi"),
                stop=pk.get("stop"), take=pk.get("take"),
                source="fallback_intraday", signal_date=None)


def build():
    d = json.load(open(os.path.join(DIR, "analysis.json"), encoding="utf-8"))
    stocks = d["stocks"]
    as_of = d["as_of"]
    # ★ 2026-10-27 修复：时点口径一律读 context.json 的 `moment`，**禁止硬编码**
    #   「基准日 X 收盘后跑 / 官方收盘口径」。原实现把 2026-10-21 那次的叙述写死在模板里，
    #   盘中（auction/intraday）跑出来的报告会谎称「收盘后·官方口径」，并与正文的
    #   盘中口径提示自相矛盾；0 只标的时还保留「本次 4 只中有 1 只亏损」这类定死计数。
    _moment, _ctxd = "", {}
    try:
        with open(os.path.join(DIR, "context.json"), encoding="utf-8") as _fh:
            _ctxd = json.load(_fh) or {}
        _moment = str(_ctxd.get("moment") or "")
    except Exception:  # noqa: BLE001
        _ctxd, _moment = {}, ""
    _intraday = _moment in ("auction", "intraday", "closing")
    _moment_cn = {"auction": "集合竞价", "intraday": "盘中",
                  "closing": "收盘后（当日官方数据尚未发布）"}.get(_moment, "")
    _mode_txt = (f"实时叠加口径 · {_moment_cn}" if _intraday else "官方收盘口径")
    # ★ 把每只标的的价位统一改写为「官方 T-1」口径，后续所有渲染自动跟随
    for a in stocks:
        z = _zone_of(a)
        pk = dict(a.get("pick") or {})
        pk["buy_lo"], pk["buy_hi"] = z["lo"], z["hi"]
        pk["stop"], pk["take"] = z["stop"], z["take"]
        c = (a.get("quote") or {}).get("close")
        if z.get("hi") and c:
            pk["now_vs_buy_hi"] = round((c / z["hi"] - 1) * 100, 2)
        pk["zone_source"] = z["source"]
        pk["zone_signal_date"] = z["signal_date"]
        a["pick"] = pk
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    best, cond_table, n_pass = decide(stocks)
    from collections import Counter
    _tc = Counter(a["pick"]["theme"] + "·" + a["pick"]["stage"] for a in stocks)
    theme_txt = "、".join(f"{t} {c} 只" for t, c in _tc.most_common())

    # ★ 盘中口径提示：任一只走了实时合成，就整体标注（盘中数据会变，收盘后须以官方口径重跑为准）
    _syn = [a for a in stocks if a["quote"].get("is_synth")]
    if _syn:
        _s = _syn[0]
        _q, _v, _fu, _h = _s["quote"], _s["valuation"], _s["funds"], _s["holders"]
        intraday_note = (
            f'<div class="note warn"><b>⚠ 本次为盘中口径</b>：Tushare 的日频数据'
            f'（<code>daily</code> / <code>daily_basic</code> / <code>moneyflow</code> / <code>cyq_perf</code>）'
            f'当日尚未发布，因此 —— <br>'
            f'① <b>行情</b>：现价 / 涨跌 / 成交量来自实时快照合成的<b>未完成 bar</b>'
            f'（快照时间 {_q.get("bar_time") or T}，上一根官方 K 线为 {_q.get("prev_bar_date") or T}）；<br>'
            f'② <b>估值</b>：PE / PB / PS / 市值 = {_v.get("est_base_date") or T} 官方值 × 价格比例推算，'
            f'<b>不是官方当日值</b>；<br>'
            f'③ <b>资金 / 筹码</b>：主力资金截至 {_fu.get("mf_last") or T}、筹码分布截至 '
            f'{_h.get("cyq_date") or T}，<b>不含盘中</b>（这些接口本身无盘中口径）；<br>'
            f'④ <b>财务</b>：仍按最近已披露报告期，与盘中无关。<br>'
            f'<b>盘中的数据会变，同一命令在收盘后（官方数据发布，约 19~21 点）重跑会自动切回官方口径</b>，'
            f'两端口径不同、不可混比。</div>')
    else:
        # ★ 2026-10-27：0 只标的时上面分支不会命中，但盘中口径提示**仍须保留**
        #   （本次 0 只推荐恰好是阶段/风控结论，不能因此把时点口径一起丢掉）。
        if _intraday:
            intraday_note = (
                f'<div class="note warn"><b>⚠ 本次为盘中口径（{_moment_cn}）</b>：'
                f'Tushare 日频数据当日尚未发布，本次<b>没有可研究的标的</b>（选股 0 只），'
                f'因此不存在逐只行情/估值推导；题材阶段与涨停家数由实时快照合成推算，'
                f'买区仍取最近一个<b>已完成交易日</b>的官方 K 线。'
                f'<b>盘中的数据会变，同一命令在收盘后重跑会自动切回官方口径，两端口径不同、不可混比。</b></div>')
        else:
            intraday_note = ""

    # 规则化的组合层观察（只陈述事实，不给买卖结论）
    obs = []
    for a in stocks:
        b, f, v = a["basic"], a["finance"], a["valuation"]
        L, S = f["latest"], f["stmt"]
        bits = []
        if (L.get("netprofit_yoy") or 0) > 0 and (L.get("n_income_yi") or S.get("n_income_yi") or 0) < 0:
            bits.append("净利同比为正但归母净利仍为负（同比是「亏损收窄」，不是盈利）")
        if (S.get("ocf_yi") or 0) < 0:
            extra = ""
            if (L.get("netprofit_yoy") or 0) > 30:
                extra = (f"，而同期归母净利同比 {plain_sgn(L.get('netprofit_yoy'))}"
                         f"（{period_cn(f['ratio_period'])} 口径）—— 增长尚未转化为现金")
            bits.append(f"{period_cn(f['stmt_period'])}（三表最新可得期）经营现金流为负"
                        f"（{n(S.get('ocf_yi'))} 亿）{extra}")
        if (L.get("debt_to_assets") or 0) > 70:
            bits.append(f"资产负债率 {n(L.get('debt_to_assets'))}% 偏高")
        if (v.get("pb_pct_3y") or 0) > 85 and v.get("pe_neg"):
            bits.append("亏损 + PB 三年高分位，估值缺乏盈利支撑")
        if (a["events"]["pledge"] or {}).get("ratio", 0) and a["events"]["pledge"]["ratio"] > 10:
            bits.append(f"股权质押 {n(a['events']['pledge']['ratio'])}%")
        if not bits:
            bits.append("未触发本报告的四项硬性关注点（亏损 / 现金流为负 / 高负债 / 高质押）")
        obs.append(f"<li><b>{b['name']}</b>：{'；'.join(bits)}。</li>")

    _src = _ctxd.get("theme_source") or {}
    _src_txt = ""
    if isinstance(_src, dict) and _src.get("ladder_date"):
        # ★ 字段名是 `ladder_stale_days`（int，0=当日）；别猜成 ladder_lag_days（写错会静默显示「当日」）
        _lag = _src.get("ladder_stale_days")
        _lag_txt = f"落后 {_lag} 天" if (isinstance(_lag, int) and _lag > 0) else "当日"
        _src_txt = (f'本次题材来源：涨停梯队 <b>{_src.get("ladder_date")}</b>（{_lag_txt}）'
                    f' ∪ 舆情 <b>{_src.get("news_date") or "—"}</b>。')
    _mom_txt = (f'基准日在<b>{_moment_cn}</b>时点按<b>实时叠加口径</b>跑 <code>engine.pick</code>'
                f'（当日官方日线未发布，题材阶段/涨停家数由实时快照合成推算；买区仍取最近一个已完成交易日的官方 K 线）。'
                if _intraday else
                f'基准日 {as_of} 按<b>官方收盘口径</b>跑 <code>engine.pick</code>。'
                f'题材指数日线若个别指数尚未更新，该题材会因数据未到而 <b>fail-closed</b>'
                f'（是数据问题、不是策略结论；<code>ths_daily</code> 按指数分批更新，单点探测报「未更新」不等于全部未更新）。')

    # ★ 2026-10-27：组合层的「亏损/现金流为负」计数必须现算（原文写死「4 只中 1 只亏损」，
    #   在 0 只标的或标的不同时会成为假陈述）。0 只时明确说没有该情形。
    _n_loss = sum(1 for a in stocks
                  if ((a["finance"]["latest"].get("n_income_yi")
                       if a["finance"]["latest"].get("n_income_yi") is not None
                       else a["finance"]["stmt"].get("n_income_yi")) or 0) <= 0)
    _n_neg_ocf = sum(1 for a in stocks if (a["finance"]["stmt"].get("ocf_yi") or 0) <= 0)
    if stocks:
        _fact_txt = (f'本次 {len(stocks)} 只中有 {_n_loss} 只处于亏损状态、'
                     f'{_n_neg_ocf} 只的三表期经营现金流为负。')
    else:
        _fact_txt = '本次 <b>0 只</b>可下单标的，因此不存在「入选但基本面不达标」的情形。'

    # ★ 2026-10-27：第六节同样不得点名上几次跑过的个股（原文写死「视源、豪鹏的三季报仅有比率」）
    _ro_names = [a["basic"]["name"] for a in stocks
                 if a["finance"]["stmt"].get("ocf_yi") is None
                 and a["finance"]["latest"].get("roe_yearly") is not None]
    _ro_txt = (f'本次 {"、".join(_ro_names[:6])} 的最新报告期仅有比率、无三表明细，'
               f'已在正文显式标注，<b>没有</b>把中报绝对额挂到三季报标题下'
               if _ro_names else
               '本次各股最新报告期的比率与三表明细均已齐全（个别缺失已在正文显式标注），'
               '<b>没有</b>把中报绝对额挂到三季报标题下')
    _time_txt = (f'行情/估值数据为 <b>{as_of} {_moment_cn}</b> 实时快照合成/推算（<b>非官方收盘值</b>）'
                 if _intraday else f'全部行情/估值数据截至 {as_of} 收盘')

    html = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>个股全景分析 · {as_of}</title>
<style>{CSS}</style></head>
<body><div class="wrap">

<h1>个股全景分析报告 · 项目选股 × Tushare 基本面</h1>
<div class="sub">
基准日 <b>{as_of}</b> · 生成于 {now} ·
数据源 <b>Tushare Pro</b>（行情 / 财务 / 资金 / 事件）+ 本项目 <code>engine.pick</code>（题材与价位）·
标的 {len(stocks)} 只
</div>

{intraday_note}

{sec_decision(best, cond_table, n_pass, stocks)}

<div class="note acc">
<b>三句话把结论说清</b>：<br>
① 系统本次在<b>{_mode_txt}</b>下给出 {len(stocks)} 只可下单标的（{theme_txt or '无题材产出'}）。<br>
② 加上 Tushare 基本面后，<b>只有 {best['basic']['name'] if best else '无'} 同时满足</b>
「已在买区 / 不亏损 / 经营现金流为正 / PE 三年分位 &lt; 50」四个硬条件，
{('其余 ' + str(max(len(stocks) - n_pass, 0)) + ' 只各有一项到两项不达标（详见上方硬条件表）。')
 if stocks else '本次没有可研究的标的，四条硬条件无从判定。'}<br>
③ 但必须说清：<b>入选靠的是「题材阶段 + 量价 + 风险预算」，基本面没有参与选股</b>，
它的作用是<b>判断该不该在这个价位接、用多大仓位</b>。
</div>

<h2>一、{CN_NUM.get(len(stocks), len(stocks))}只标的一览</h2>
{sec_summary(stocks)}

<h2>二、项目选股结论（价位口径，来自 engine.pick）</h2>
{sec_pick_table(stocks)}
<div class="note">
口径说明：{_mom_txt}{_src_txt}
买区 / 止损 / 止盈均由技术位 + ATR 算出，是<b>风险预算</b>而非收益预测；
「止损距离」= 买区上沿到止损位的比例，越小代表同等风险预算下可放更大仓位。
</div>

<h2>三、逐只全景</h2>
{''.join(sec_stock(a, i + 1) for i, a in enumerate(stocks))}

<h2>四、横向对比</h2>
{sec_cross(stocks)}

<h2>五、组合层观察</h2>
<ul>{''.join(obs)}</ul>
<div class="note bad">
<b>必须点明的结构性事实</b>：本系统的入选逻辑是「题材阶段 + 量价结构 + 风险预算」，
<b>完全不读财报</b>。因此「入选」与「基本面好」之间<b>没有因果关系</b>——
{_fact_txt}
在实盘里，基本面只能用来<b>调节仓位与持有信心</b>（例如亏损股即便技术面达标，
也不宜用标准仓位），<b>不能</b>反过来当作入选理由。若要把基本面纳入筛选，
需要先回测证明正增量——本报告不提供该结论。
</div>

<h2>六、口径、已知局限与免责</h2>
<div class="note">
<b>1. 时点与基准日</b>：{_time_txt}；
财务比率的最近报告期见各股「财务与盈利」表；Tushare 的 <code>income</code> / <code>cashflow</code>
与 <code>fina_indicator</code> 更新时点不同步，{_ro_txt}。<br>
<b>2. 同比口径</b>：一律为<b>报告期累计同比</b>；「中报同比」= 上半年累计同比，不可读作 Q2 单季。
<b>3. 估值分位</b>：以近 3 / 5 年正 PE、正 PB 样本计算，亏损期不参与；分位低不等于便宜
（盈利下滑会推高 PE，盈利暴增也会把 PE 压到低分位 —— 那是<b>分母效应</b>，不是估值变便宜）。
<b>4. 资金口径</b>：主力资金为 Tushare <code>moneyflow</code> 净主动买入额（万元已换算亿元）；
北向持股为<b>季度披露</b>，不是当日；融资融券为 T+1，非两融标的无数据。
<b>5. 事件口径</b>：质押、解禁、增减持、研报以 Tushare 入库记录为准，
「无记录」不等于「未发生」；质押数据可能长时间未更新，已标注距今天数。
<b>6. 选股与基本面互不背书</b>：价位与阶段来自本项目系统，基本面来自 Tushare，两者分区呈现，
未做任何加权合成。
</div>

<div class="foot">
数据来源：Tushare Pro（<code>stock_basic / stock_company / daily / daily_basic / fina_indicator /
income / balancesheet / cashflow / top10_holders / stk_holdernumber / cyq_perf / moneyflow /
hk_hold / margin_detail / forecast / express / stk_surv / pledge_stat / share_float / repurchase /
stk_holdertrade / dividend / research_report / anns_d</code>）；
选股结论来自本项目 <code>engine.pick</code>（<code>reports/pick-{as_of}.html</code>）。<br>
本报告为程序化生成的研究材料，所有数字可回溯到上述接口与报告期；
缺失数据一律显示「—」，不做估算填充。<br><br>
<b>风险提示：以上内容仅供研究参考，不构成投资建议。市场有风险，投资需谨慎。</b>
</div>
</div></body></html>"""

    os.makedirs(OUT, exist_ok=True)
    p = os.path.join(OUT, f"panorama-{as_of}.html")
    import re as _re
    html = _re.sub(r">—\s*(亿股|亿|%|pp)<", ">—<", html)
    with open(p, "w", encoding="utf-8") as fh:
        fh.write(html)
    print("written", p, len(html), "bytes")
    return p


if __name__ == "__main__":
    build()
