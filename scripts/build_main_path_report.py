#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""★ 主路径定稿报告 —— 96 组合网格寻优 + 样本外验证（2026-10-01 · 同源口径）。

口径说明（★ 关键）
------------------
本报告为**同源版**：寻优脚本带 `--news-dir`，把回补的政策消息题材并入 `th_members`，
与线上 `theme_pick.resolve_themes`（ladder ∪ 政策消息）**同源**。

输入： data/backtest/main_path_grid_news_curves.json   （同源 · 96 组 + 资金曲线）
       data/backtest/main_path_walkforward_news.json   （同源 · 单次留出 + 滚动窗口）
对照： data/backtest/main_path_grid_curves.json        （纯量价 · 40 热门概念板块）
产出： reports/main-path-<today>.html

风格复用 `build_portfolio_report.CSS/_svg`（纪律：报告脚本一律复用）。
必须带「已知局限」章节 + 末尾免责声明。
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config.settings import DATA_DIR  # noqa: E402
from scripts.build_portfolio_report import CSS, _svg  # noqa: E402

OUT_DIR = ROOT / "reports"
BD = DATA_DIR / "backtest"

MAIN_LBL = "tp6/stop6·120日"
MAIN_POOL, MAIN_POS = 1, 10
TOP_LBL = "tp4.5/stop5·120日"
TOP_POOL, TOP_POS = 3, 10


def _fmt(v, suffix="", digits=2, sign=False):
    if v is None:
        return "—"
    fmt = f"{{:+.{digits}f}}" if sign else f"{{:.{digits}f}}"
    return fmt.format(v) + suffix


def _cls(v):
    if v is None:
        return ""
    return "pos" if v > 0 else ("neg" if v < 0 else "")


def _find(R, lbl, pool=None, pos=None):
    out = [r for r in R if r["label"] == lbl]
    if pool is not None:
        out = [r for r in out if r["plan_per_theme"] == pool]
    if pos is not None:
        out = [r for r in out if r["max_pos"] == pos]
    return out[0] if out else None


def _seg(eq, a, b):
    """子区间收益（%）。不重跑仿真：策略无未来函数、配置窗内固定。"""
    if eq is None or b <= a:
        return None
    return (eq[b - 1] / eq[a - 1] - 1) * 100


def _ann(v, days):
    if v is None or days <= 0 or (1 + v / 100) <= 0:
        return None
    return ((1 + v / 100) ** (244 / days) - 1) * 100


def _top(R, n):
    return sorted(
        R,
        key=lambda r: (-r["total_return_pct"], -r["trade_win_pct"], r["max_drawdown_pct"],
                       r["plan_per_theme"], r["max_pos"], r["label"]),
    )[:n]


def render() -> str:
    grid = json.loads((BD / "main_path_grid_news_curves.json").read_text(encoding="utf-8"))
    wf = json.loads((BD / "main_path_walkforward_news.json").read_text(encoding="utf-8"))
    qgrid = json.loads((BD / "main_path_grid_curves.json").read_text(encoding="utf-8"))

    R = grid["results"]
    Q = qgrid["results"]
    dates = grid.get("dates") or []
    nm = grid.get("news_merge") or {}
    fp = grid["fingerprint"]
    w = grid["window"]
    bench = grid.get("benchmark_index_pct")
    qbench = qgrid.get("benchmark_index_pct")

    pa, pb = wf["protocol_A_holdout"], wf["protocol_B_rolling"]
    cc = wf["candidate_compare"]
    main_c, top_c = cc["robust"], cc["grid_best"]

    r_main = _find(R, MAIN_LBL, MAIN_POOL, MAIN_POS)
    r_top = _find(R, TOP_LBL, TOP_POOL, TOP_POS)
    q_main = _find(Q, MAIN_LBL, MAIN_POOL, MAIN_POS)
    q_top = _find(Q, TOP_LBL, TOP_POOL, TOP_POS)

    qwf = json.loads((BD / "main_path_walkforward.json").read_text(encoding="utf-8"))
    q_robust = qwf["candidate_compare"]["robust"]

    # ---- 消息前 / 消息后分段（唯一可用的天然对照） ----
    i_msg = next((i for i, d in enumerate(dates) if str(d) >= "20251009"), None)
    seg_rows = []
    if i_msg:
        for tag, r, q in (
            ("主路径 tp6/stop6·120日 池1 仓10", r_main, q_main),
            ("网格第一 tp4.5/stop5·120日 池3 仓10", r_top, q_top),
        ):
            nm_pre, nm_post = _seg(r["equity_curve"], 0, i_msg), _seg(r["equity_curve"], i_msg, len(dates))
            qn_pre, qn_post = _seg(q["equity_curve"], 0, i_msg), _seg(q["equity_curve"], i_msg, len(dates))
            seg_rows.append((tag, nm_pre, nm_post, qn_pre, qn_post))

    # ---- 资金曲线（同源：主路径 vs 网格第一） ----
    curves = [
        ("tp4.5/stop5·120日 池3 仓10（同源网格第一）",
         [x / r_top["equity_curve"][0] * 100 for x in r_top["equity_curve"]], "#d29922"),
        ("tp6/stop6·120日 池1 仓10（同源·主路径）",
         [x / r_main["equity_curve"][0] * 100 for x in r_main["equity_curve"]], "#3fb950"),
    ]
    svg = _svg(curves, dates)

    # ---- 消息前 / 后分段图（归一化到消息段起点） ----
    seg_curves = []
    if i_msg:
        for tag, r, color in (("主路径（消息前段归一到 100）",
                               r_main, "#3fb950"),
                              ("网格第一（消息前段归一到 100）",
                               r_top, "#d29922")):
            eq = r["equity_curve"]
            base = eq[i_msg - 1]
            seg_curves.append((tag, [x / base * 100 for x in eq[i_msg - 1:]], color))
    seg_svg = _svg(seg_curves, dates[i_msg - 1:] if i_msg else []) if seg_curves else ""

    # ---- 网格 Top 12（同源） ----
    rows = ""
    for r in _top(R, 12):
        is_main = (r["label"] == MAIN_LBL and r["plan_per_theme"] == MAIN_POOL
                   and r["max_pos"] == MAIN_POS)
        is_top = (r["label"] == TOP_LBL and r["plan_per_theme"] == TOP_POOL
                  and r["max_pos"] == TOP_POS)
        cls = ' class="hl"' if is_main else (' class="hl2"' if is_top else "")
        mark = " ★主路径" if is_main else (" ◆同源网格第一" if is_top else "")
        rows += (f'<tr{cls}><td class="lbl">{r["label"]}{mark}</td>'
                 f'<td>{r["plan_per_theme"]}</td><td>{r["max_pos"]}</td>'
                 f'<td class="{_cls(r["total_return_pct"])}">{_fmt(r["total_return_pct"],"%",2,True)}</td>'
                 f'<td>{_fmt(r["trade_win_pct"],"%",1)}</td>'
                 f'<td>{_fmt(r["max_drawdown_pct"],"%",2)}</td>'
                 f'<td>{r["n_trades"]}</td></tr>')

    # ---- 滚动窗口表 ----
    wrows = ""
    n_pos = 0
    for i, x in enumerate(pb["windows"], 1):
        if (x["champ_oos_ret"] or 0) > 0:
            n_pos += 1
        wrows += (f'<tr><td>{i}</td><td class="dim">{x["is"][0]}~{x["is"][1]}</td>'
                  f'<td class="dim">{x["oos"][0]}~{x["oos"][1]}</td>'
                  f'<td class="lbl">{x["champ"]}</td>'
                  f'<td class="{_cls(x["champ_is_ret"])}">{_fmt(x["champ_is_ret"],"%",2,True)}</td>'
                  f'<td class="{_cls(x["champ_oos_ret"])}">{_fmt(x["champ_oos_ret"],"%",2,True)}</td>'
                  f'<td>{x["champ_oos_pct"]}%</td></tr>')

    # ---- 候选对照 ----
    crows = ""
    for tag in ("grid_best", "robust"):
        c = cc.get(tag)
        if not c:
            continue
        name = (f'{c["label"]} 池{c["pool"]} 仓{c["pos"]}'
                + ("（同源网格第一）" if tag == "grid_best" else "（同源·主路径）"))
        crows += (f'<tr><td class="lbl">{name}</td>'
                  f'<td class="{_cls(c["full_ret"])}">{_fmt(c["full_ret"],"%",2,True)}</td>'
                  f'<td>{_fmt(c["full_win"],"%",1)}</td>'
                  f'<td>{_fmt(c["full_dd"],"%",2)}</td>'
                  f'<td class="{_cls(c["is_ret"])}">{_fmt(c["is_ret"],"%",2,True)}</td>'
                  f'<td class="{_cls(c["oos_ret"])}">{_fmt(c["oos_ret"],"%",2,True)}</td>'
                  f'<td class="dim">{_fmt(c["oos_annualised"],"%",2,True)}</td></tr>')

    yrows = ""
    years = sorted(set(main_c.get("by_year", {})) | set(top_c.get("by_year", {})))
    for y in years:
        g = top_c.get("by_year", {}).get(y)
        rr = main_c.get("by_year", {}).get(y)
        yrows += (f'<tr><td class="lbl">{y}</td>'
                  f'<td class="{_cls(g)}">{_fmt(g,"%",2,True)}</td>'
                  f'<td class="{_cls(rr)}">{_fmt(rr,"%",2,True)}</td></tr>')

    # ---- 滚动 12 个月窗口 ----
    main_r = main_c.get("rolling_12m") or {}
    top_r = top_c.get("rolling_12m") or {}
    rrows = ""
    for tag, name, r in (("robust", "主路径 tp6/stop6·池1 仓10", main_r),
                         ("grid_best", "同源网格第一 tp4.5/stop5·池3 仓10", top_r)):
        if not r:
            continue
        rrows += (f'<tr><td class="lbl">{name}</td>'
                  f'<td>{r.get("n_windows")}</td>'
                  f'<td>{r.get("pos_windows")}</td>'
                  f'<td>{_fmt(r.get("pos_ratio_pct"),"%",1)}</td>'
                  f'<td class="{_cls(r.get("median_ret"))}">{_fmt(r.get("median_ret"),"%",2,True)}</td>'
                  f'<td class="{_cls(r.get("worst_ret"))}">{_fmt(r.get("worst_ret"),"%",2,True)}</td>'
                  f'<td class="{_cls(r.get("best_ret"))}">{_fmt(r.get("best_ret"),"%",2,True)}</td></tr>')

    # ---- 口径对照（同源 vs 纯量价） ----
    mrows = ""
    for tag, l, p, x, c in (("主路径", MAIN_LBL, MAIN_POOL, MAIN_POS, main_c),
                            ("同源网格第一", TOP_LBL, TOP_POOL, TOP_POS, top_c)):
        n = _find(R, l, p, x)
        q = _find(Q, l, p, x)
        mrows += (f'<tr><td class="lbl">{tag}</td>'
                  f'<td class="{_cls(n["total_return_pct"])}">{_fmt(n["total_return_pct"],"%",2,True)}</td>'
                  f'<td>{_fmt(n["trade_win_pct"],"%",1)}</td>'
                  f'<td>{_fmt(n["max_drawdown_pct"],"%",2)}</td>'
                  f'<td class="{_cls(q["total_return_pct"])}">{_fmt(q["total_return_pct"],"%",2,True)}</td>'
                  f'<td>{_fmt(q["trade_win_pct"],"%",1)}</td>'
                  f'<td>{_fmt(q["max_drawdown_pct"],"%",2)}</td></tr>')

    seg_html = ""
    if seg_rows:
        srows = ""
        for tag, np_, np2, qp_, qp2 in seg_rows:
            srows += (f'<tr><td class="lbl">{tag}</td>'
                      f'<td class="{_cls(np_)}">{_fmt(np_,"%",2,True)}</td>'
                      f'<td class="{_cls(np2)}">{_fmt(np2,"%",2,True)}</td>'
                      f'<td class="dim">{_fmt(qp_,"%",2,True)}</td>'
                      f'<td class="dim">{_fmt(qp2,"%",2,True)}</td></tr>')
        seg_html = f"""
<h2>六、消息前后分段检验（天然对照） <span class="en">News on/off</span></h2>
<p class="lead">回补消息只覆盖 <b>{dates[i_msg]}</b> 起的 <b>{len(dates) - i_msg}</b> 个交易日
（此前 <b>{i_msg}</b> 日<b>无消息数据</b>）。这给出一个天然的前后对照：
<b>同一套参数</b>在两个时段的收益差，就是「消息题材进入候选池」的表观贡献。</p>
<table>
  <thead><tr><th>方案</th><th>同源 · 消息前段</th><th>同源 · 消息段</th>
  <th>纯量价 · 前段</th><th>纯量价 · 消息段</th></tr></thead>
  <tbody>{srows}</tbody>
</table>
{seg_svg}
<p class="dim">主路径在<b>有消息时段明显更强</b>（{_fmt(seg_rows[0][2],'%',2,True)} vs 前段
{_fmt(seg_rows[0][1],'%',2,True)}），而同源的「网格收益率第一」在消息段直接转负
（{_fmt(seg_rows[1][2],'%',2,True)}）。<b>纪律提醒</b>：这是<b>分段描述</b>，不是因果归因 ——
两段的市场环境本身就不同（2025Q4 后指数走强），消息贡献与 beta 无法由此分离。</p>
"""
    else:
        seg_html = ""

    html = f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>主路径定稿 · 同源网格寻优与样本外验证</title>
<style>{CSS}
.pos{{color:var(--red)}} .neg{{color:var(--green)}} .dim{{color:var(--fg3)}}
table{{width:100%;border-collapse:collapse;margin:14px 0;font-size:13px}}
th{{text-align:left;padding:9px 10px;border-bottom:1px solid var(--line);color:var(--fg2);
font-weight:600;font-size:12px}}
td{{padding:9px 10px;border-bottom:1px solid #21262d;font-variant-numeric:tabular-nums}}
tr.hl td{{background:#0f2417}}
tr.hl2 td{{background:#1f1a0d}}
td.lbl{{color:var(--fg);font-weight:500}}
code{{background:var(--bg3);padding:1px 5px;border-radius:4px;font-size:12px;color:var(--amber)}}
.warn{{background:#2d1a0d;border:1px solid #6b4423;border-radius:8px;padding:16px 20px;margin:18px 0}}
.warn h4{{color:var(--amber);font-size:14px;margin-bottom:8px}}
.ok{{background:#0f2417;border:1px solid #2d6b45;border-radius:8px;padding:16px 20px;margin:18px 0}}
.ok h4{{color:#3fb950;font-size:14px;margin-bottom:8px}}
.info{{background:#0d1f2d;border:1px solid #1f4b6b;border-radius:8px;padding:16px 20px;margin:18px 0}}
.info h4{{color:#58a6ff;font-size:14px;margin-bottom:8px}}
ol,ul{{padding-left:22px;color:var(--fg2)}} li{{margin:6px 0}}
.kpi{{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin:18px 0}}
@media(max-width:900px){{.kpi{{grid-template-columns:repeat(2,1fr)}}}}
.kpi .c{{background:var(--bg2);border:1px solid var(--line);border-radius:9px;padding:14px 16px}}
.kpi .n{{font-size:22px;font-weight:700;font-variant-numeric:tabular-nums}}
.kpi .t{{font-size:11px;color:var(--fg3);margin-top:4px}}
.bias{{background:#3d1d1d;border:1px solid #8b2c2c;border-left:5px solid #f85149;
border-radius:8px;padding:14px 18px;margin:0 0 18px}}
.bias b{{color:#ff7b72}}
</style></head><body><div class="wrap">

<header>
  <div class="kicker">主路径定稿 · 同源口径（含政策消息题材） · 网格寻优 + 样本外验证</div>
  <h1>与线上同源后，稳健解自己变成了网格第一</h1>
  <p class="sub">{w['start']} ~ {w['end']}（{w['days']} 个交易日）·
     三维网格（几何 × 挂单池 × 仓位上限）= {grid['n_combos']} 组 ·
     题材来源 <b>{fp.get('theme_source')}</b>（并入 {nm.get('new_themes_added', 0)} 个政策题材，
     合计 {nm.get('themes_total', 0)} 个板块，{nm.get('days_with_policy', 0)}/{w['days']} 日有政策消息）</p>
  <div class="meta">
    <span><b>判定口径</b> 收益率优先 · 胜率 ≥ {fp['min_win']:.0f}% 做门槛</span>
    <span><b>门槛</b> 题材涨停 ≥ {fp['min_limit']} 家 · 同题材持仓 ≤{fp['per_theme']}</span>
    <span><b>成本</b> 买 0.175% / 卖 0.225%</span>
    <span><b>生成</b> {datetime.now():%Y-%m-%d %H:%M}</span>
  </div>
</header>

<div class="bias">
  <p style="margin:0;font-size:13px;color:var(--fg2)">
  ⚠️ <b>本页所有绝对收益数字都不可当作实盘预期。</b>
  回测用 <code>ths_member</code> 的<b>当前</b>成分股套历史（成分股前视偏差），
  已退出的成分被剔除、新纳入的被追溯 ⇒ <b>系统性乐观偏差</b>。
  <b>只有「配置之间的相对排序」可用</b>，"+{_fmt(main_c['full_ret'],'%',1)}%" 这类数字
  只能读作「比同网格其他配置更好」，不能读作「能赚这么多」。</p>
</div>

<div class="info">
  <h4>ℹ️ 本版相对上一版的唯一变化：口径对齐</h4>
  <p style="color:var(--fg2);font-size:13px;margin:0">
  上一版寻优用了 <code>PF.load_themes_cached</code> —— <b>只有 40 个热门概念板块，完全不读 news</b>；
  而线上 <code>theme_pick.resolve_themes</code> 是 <b>ladder ∪ 政策消息</b>。
  两者题材来源不同，因此上一版结论只是「纯量价口径下的最优」。
  本版给寻优脚本加 <code>--news-dir</code>（并修掉一个<b>缓存指纹缺口</b>：缓存名不含题材来源，
  导致并入消息后仍命中旧缓存、结果逐位一致），重跑同源 {grid['n_combos']} 组。</p>
</div>

<h2>一、结论 <span class="en">Bottom line</span></h2>
<div class="ok">
  <h4>✓ 主路径定稿（同源口径）：tp6/stop6·120日 · 挂单池 1 只/题材 · 仓位上限 10</h4>
  <ul>
    <li><b>全期收益 {_fmt(main_c['full_ret'],'%',2,True)}</b>（{w['days']} 交易日）、
        <b>胜率 {_fmt(main_c['full_win'],'%',1)}</b>、
        <b>最大回撤 {_fmt(main_c['full_dd'],'%',2)}</b>、
        成交 <b>{main_c['n_trades']}</b> 笔</li>
    <li><b>同源口径下它自己就是网格收益率第一</b>（与 <code>tp6/stop无</code> 逐位一致
        ⇒ <b>止损从未触发</b>，印证「固定百分比止损有害」的既有实测）</li>
    <li><b>样本外（{pa['oos'][0]} 起）收益 {_fmt(main_c['oos_ret'],'%',2,True)}</b>
        —— 纯量价口径下同一组只有 <b>{_fmt(q_robust['oos_ret'],'%',2,True)}</b>
        ⇒ 同源后由「几乎为零」变为正</li>
    <li>分年度 <b>三年全正</b>：
        {_fmt(main_c['by_year'].get('2024'),'%',1,True)} /
        {_fmt(main_c['by_year'].get('2025'),'%',1,True)} /
        {_fmt(main_c['by_year'].get('2026'),'%',1,True)}</li>
    <li>与线上现行几何 <code>tp6/stop6/120</code> <b>完全一致</b>，只把挂单池与仓位上限
        调到本次实测最优 —— <b>不需要改动任何价位公式</b></li>
  </ul>
</div>
<div class="warn">
  <h4>⚠️ 「收益率第一」这件事，本版暂时成立，但仍不能当成已验证</h4>
  <ol>
    <li><b>单次留出检验仍然打脸</b>：IS（{pa['is'][0]}~{pa['is'][1]}）选出的冠军
        是 <code>{pa['champ']}</code>，其 IS 收益 {_fmt(pa['champ_is_ret'],'%',2,True)}，
        移到 OOS 变成 <b>{_fmt(pa['champ_oos_ret'],'%',2,True)}</b>
        （OOS 分位 {pa['champ_oos_pct']}%）。<b>Spearman(IS, OOS) = {pa['spearman_is_oos']}</b>
        —— 跨期排名仍<b>无正预测力</b>。</li>
    <li><b>滚动窗口 {pb['n_windows']} 窗仍选出 {pb['unique_champs']} 个不同冠军</b>
        （几何始终 tp6、仓位始终 10，只有挂单池在 1/5 间摆动），
        冠军 OOS 分位均值 {pb['avg_oos_pct']}%（近似随机）。</li>
    <li>因此「主路径 = 网格第一」这一巧合<b>不构成新的选型依据</b>；选型逻辑仍是上一版的
        <b>结构稳健性 + 一次人工风险偏好判断</b>。本版只是<b>修正了口径</b>，不是<b>验证了最优</b>。</li>
  </ol>
</div>
<p class="lead">主路径本身已经定稿（上一版就已定稿），本版的作用是：<b>让报告的收益数字与线上链路
同源，从而可用于「线上预期」的量级参考</b>，并顺带修正一个会静默传播错误结论的缓存指纹缺口。</p>

<h2>二、资金曲线 <span class="en">Equity</span></h2>
{svg}
<p class="dim">同源口径下，主路径（绿）与同源网格第一（黄）：
主路径 {_fmt(main_c['full_ret'],'%',2,True)} / 回撤 {_fmt(main_c['full_dd'],'%',2)}；
网格第一 {_fmt(top_c['full_ret'],'%',2,True)} / 回撤 {_fmt(top_c['full_dd'],'%',2)}。</p>

<h2>三、同源网格 Top 12（收益率排序） <span class="en">Grid</span></h2>
<table>
  <thead><tr><th>离场几何</th><th>挂单池</th><th>仓位上限</th><th>收益</th>
  <th>胜率</th><th>最大回撤</th><th>成交</th></tr></thead>
  <tbody>{rows}</tbody>
</table>
<p class="dim">共 {grid['n_combos']} 组。同日买入持有上证 {_fmt(bench,'%',2,True)}%。
<span style="color:#3fb950">绿色底</span>=主路径定稿；<span style="color:#d29922">黄色底</span>=同源网格收益率第一。
注意：<b>仓位上限 10 普遍优于 20/30/50</b>，与「越分散越稳」的直觉相反 ——
本策略信号少、单笔持有长（{_fmt(r_main['hold_mean_days'],'日',1)}），
过度分散会把资金摊到低质量信号上。</p>

<h2>四、样本外验证 <span class="en">Out-of-sample</span></h2>
<h3 style="font-size:14px;color:var(--fg2);margin:16px 0 6px">协议 A · 单次留出</h3>
<table>
  <thead><tr><th>候选</th><th>全期</th><th>胜率</th><th>回撤</th><th>IS 收益</th><th>OOS 收益</th><th>OOS 年化</th></tr></thead>
  <tbody>{crows}</tbody>
</table>
<h3 style="font-size:14px;color:var(--fg2);margin:16px 0 6px">协议 B · 滚动窗口（IS 250 日 / OOS 63 日 / 步长 63 日）</h3>
<table>
  <thead><tr><th>窗</th><th>IS 区间</th><th>OOS 区间</th><th>窗内选中</th>
  <th>IS 收益</th><th>OOS 收益</th><th>OOS 分位</th></tr></thead>
  <tbody>{wrows}</tbody>
</table>
<p class="dim">{pb['n_windows']} 个窗口选出 {pb['unique_champs']} 个不同冠军，
其中 <b>{n_pos}/{pb['n_windows']} 窗 OOS 为正</b>；冠军 OOS 分位均值 <b>{pb['avg_oos_pct']}%</b>。
相对上一版（纯量价）的改善：几何<b>始终 tp6</b>、仓位<b>始终 10</b>，摆动只发生在挂单池 1↔5，
说明同源后政策的加入让结构结论更稳。</p>

<h2>五、分年度稳定性 <span class="en">By year</span></h2>
<table>
  <thead><tr><th>年度</th><th>同源网格第一 tp4.5/stop5</th><th>主路径 tp6/stop6</th></tr></thead>
  <tbody>{yrows}</tbody>
</table>
<p class="dim">主路径<b>三年全正</b>；同源网格第一在 2026 年回吐
{_fmt(top_c['by_year'].get('2026'),'%',2,True)}。
⚠️ <b>但「分年度」只有 3 个观测点</b>（且 2026 在窗口内不满一年），
用它下「稳定」的结论统计效力很弱。下面用滚动窗口补强。</p>

<h3 style="font-size:14px;color:var(--fg2);margin:18px 0 6px">★ 滚动 12 个月窗口（244 交易日 / 步长 20 日）—— 比 3 个年度点稳健得多</h3>
<table>
  <thead><tr><th>候选</th><th>窗口数</th><th>正收益窗口</th><th>占比</th><th>中位收益</th><th>最差窗口</th><th>最好窗口</th></tr></thead>
  <tbody>{rrows}</tbody>
</table>
<p class="dim">主路径在 <b>{main_r.get('n_windows')}</b> 个滚动 12 个月窗口中
<b>{main_r.get('pos_windows')} 个为正（{_fmt(main_r.get('pos_ratio_pct'),'%',1)}）</b>，
<b>最差窗口 {_fmt(main_r.get('worst_ret'),'%',2,True)}</b> ——
即「任意时点买入并持有 12 个月」都不亏。同源网格第一只有
{_fmt(top_r.get('pos_ratio_pct'),'%',1)} 为正、最差窗口
{_fmt(top_r.get('worst_ret'),'%',2,True)}。
<b>这是本报告里对主路径最有力的一条证据</b>（仍受前视偏差与窗口重叠影响，
22 个窗口高度重叠，不等于 22 个独立样本）。</p>
{seg_html}
<h2>七、口径对照（同源 vs 纯量价） <span class="en">Same source vs quant-only</span></h2>
<table>
  <thead><tr><th>方案</th><th>同源收益</th><th>同源胜率</th><th>同源回撤</th>
  <th>纯量价收益</th><th>纯量价胜率</th><th>纯量价回撤</th></tr></thead>
  <tbody>{mrows}</tbody>
</table>
<p class="dim">并入政策消息题材后：主路径 {_fmt(q_main['total_return_pct'],'%',2,True)}
→ <b>{_fmt(r_main['total_return_pct'],'%',2,True)}</b>，胜率
{_fmt(q_main['trade_win_pct'],'%',1)} → <b>{_fmt(r_main['trade_win_pct'],'%',1)}</b>，
回撤 {_fmt(q_main['max_drawdown_pct'],'%',2)} → <b>{_fmt(r_main['max_drawdown_pct'],'%',2)}</b>
（<b>收益升、风险降</b>）。而上一版纯量价的「收益率第一」tp4.5/stop5·池3 同源后只剩
{_fmt(r_top['total_return_pct'],'%',2,True)}% —— <b>排名整体翻转</b>，
再次印证纪律 12：「口径变更必须重跑全部比较对象，且结论要连着口径一起报告」。</p>
<p class="dim">上证对照：{w['start']}~{w['end']} 纯量价口径 {_fmt(qbench,'%',2,True)}% ／
同源口径 {_fmt(bench,'%',2,True)}%（同一时间窗，差异来自数据终点对齐方式）。</p>

<h2>八、已知局限（必须连同结论一起读） <span class="en">Limitations</span></h2>
<ol>
  <li><b>成分股前视偏差仍在</b>：<code>ths_member</code> 用<b>当前</b>成分套历史
      ⇒ <b>绝对收益不可信</b>，本报告只用于<b>相对比较</b>（主路径 vs 网格第一、同源 vs 纯量价）。</li>
  <li><b>回补消息与实盘口径不同</b>：<code>pro.major_news</code> 回补 2024 起可回溯，但
      <b>条数偏低</b>（20260930 实测：回补 15 条 vs 实盘 48 条），
      题材集合一致但<b>定量偏低</b> ⇒ 本报告只能读「会不会有增量」，不能读「增量多少」。</li>
  <li><b>消息前 / 后分段不是因果实验</b>：两段市场环境不同（后段指数走强），
      消息贡献与 beta 无法分离。分段表是<b>描述</b>，不是<b>归因</b>。</li>
  <li><b>窗口边界换仓不连续</b>：滚动窗口假定可无成本换仓。本策略均持
      {_fmt(r_main['hold_mean_days'],'日',1)}，而 OOS 窗仅 63 日
      ⇒ 该假设的影响<b>比短线策略更大</b>。</li>
  <li><b>窗口数少</b>：{w['days']} 个交易日最多切 {pb['n_windows']} 个滚动窗，统计效力有限。
      结论方向可信，精确数值不可。</li>
  <li><b>主路径选型含一次人工判断</b>：上一版是在「收益几乎并列」的两组之间按<b>回撤</b>取舍。
      这是<b>风险偏好</b>决定，不是纯数据结论 —— 已明确标注。本版虽「顺带」成为网格第一，
      <b>但不改变这一定性</b>。</li>
  <li><b>本报告不推翻既有结构结论</b>：「无最优离场几何」「系统在组合层约等于买入持有指数」
      仍然成立，主路径定稿只是<b>在既有几何下选池与仓位</b>。</li>
  <li><b>本金口径</b>：默认 <code>--capital 0</code>，只给价位与距离，不输出股数金额。</li>
</ol>

<h2>九、下一步 <span class="en">Next</span></h2>
<ul>
  <li>定时任务已改为<b>每交易日早 08:40</b>（原每 6 小时 → 12 小时 → 交易日早盘前），绑定本主路径链路。</li>
  <li><b>把回补窗口前推到 2024</b>，使全窗口同源（当前回补仅覆盖 {nm.get('days_with_policy', 0)} 日）。
      ⚠️ 但注意 <code>major_news</code> 回溯起点为 2024，前段能否补齐取决于数据可得性。</li>
  <li>可继续追问：主路径在<b>不同市场环境</b>（up/down/range）下的表现差异；
      挂单池 = 1 是「最优」还是「信号本就稀少」的副产品。</li>
</ul>

<footer>
  <p>本报告用于策略研究，<b>不构成投资建议</b>，不承诺任何收益。
     回测含前视偏差与理想化成交假设，实盘结果可能显著不同。</p>
</footer>
</div></body></html>"""
    return html


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    html = render()
    out = OUT_DIR / f"main-path-{datetime.now():%Y%m%d}.html"
    out.write_text(html, encoding="utf-8")
    print(f"[report] → {out}  ({len(html):,} 字节)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
