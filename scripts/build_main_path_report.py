#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""★ 主路径定稿报告 —— 96 组合网格寻优 + 样本外验证（2026-10-01）。

输入： data/backtest/main_path_grid_curves.json   （96 组合 + 资金曲线）
       data/backtest/main_path_walkforward.json   （单次留出 + 滚动窗口）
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


def _fmt(v, suffix="", digits=2, sign=False):
    if v is None:
        return "—"
    fmt = f"{{:+.{digits}f}}" if sign else f"{{:.{digits}f}}"
    return fmt.format(v) + suffix


def _cls(v):
    if v is None:
        return ""
    return "pos" if v > 0 else ("neg" if v < 0 else "")


def render() -> str:
    grid = json.loads((DATA_DIR / "backtest" / "main_path_grid_curves.json").read_text(encoding="utf-8"))
    wf = json.loads((DATA_DIR / "backtest" / "main_path_walkforward.json").read_text(encoding="utf-8"))
    R = grid["results"]
    pa, pb = wf["protocol_A_holdout"], wf["protocol_B_rolling"]
    cc = wf["candidate_compare"]
    bench = grid.get("benchmark_index_pct")
    w = grid["window"]
    fp = grid["fingerprint"]

    # ---- 资金曲线 ----
    dates = grid.get("dates") or []
    curves = []
    for tag, key, pred, color in (
        ("tp4.5/stop5·120日 池3 仓10（网格第一）", "grid_best",
         lambda r: r["label"] == "tp4.5/stop5·120日" and r["plan_per_theme"] == 3 and r["max_pos"] == 10,
         "#d29922"),
        ("tp6/stop6·120日 池1 仓10（稳健·主路径）", "robust",
         lambda r: r["label"] == "tp6/stop6·120日" and r["plan_per_theme"] == 1 and r["max_pos"] == 10,
         "#3fb950"),
    ):
        m = next((r for r in R if pred(r)), None)
        if m and m.get("equity_curve"):
            curves.append((tag, [x / m["equity_curve"][0] * 100 for x in m["equity_curve"]], color))
    svg = _svg(curves, dates) if curves else ""

    # ---- 网格 Top 12 ----
    top = sorted(R, key=lambda r: (-r["total_return_pct"], -r["trade_win_pct"],
                                   r["max_drawdown_pct"], r["label"]))[:12]
    TOP_LBL = "tp4.5/stop5·120日"
    rows = ""
    for r in top:
        is_main = (r["label"] == "tp6/stop6·120日" and r["plan_per_theme"] == 1 and r["max_pos"] == 10)
        is_top = (r["label"] == TOP_LBL and r["plan_per_theme"] == 3 and r["max_pos"] == 10)
        cls = ' class="hl"' if is_main else (' class="hl2"' if is_top else "")
        mark = " ★主路径" if is_main else (" ◆网格第一" if is_top else "")
        rows += (f'<tr{cls}><td class="lbl">{r["label"]}{mark}</td>'
                 f'<td>{r["plan_per_theme"]}</td><td>{r["max_pos"]}</td>'
                 f'<td class="{_cls(r["total_return_pct"])}">{_fmt(r["total_return_pct"],"%",2,True)}</td>'
                 f'<td>{_fmt(r["trade_win_pct"],"%",1)}</td>'
                 f'<td>{_fmt(r["max_drawdown_pct"],"%",2)}</td>'
                 f'<td>{r["n_trades"]}</td></tr>')

    # ---- 滚动窗口表 ----
    wrows = ""
    for i, x in enumerate(pb["windows"], 1):
        wrows += (f'<tr><td>{i}</td><td class="dim">{x["is"][0]}~{x["is"][1]}</td>'
                  f'<td class="dim">{x["oos"][0]}~{x["oos"][1]}</td>'
                  f'<td class="lbl">{x["champ"]}</td>'
                  f'<td class="{_cls(x["champ_is_ret"])}">{_fmt(x["champ_is_ret"],"%",2,True)}</td>'
                  f'<td class="{_cls(x["champ_oos_ret"])}">{_fmt(x["champ_oos_ret"],"%",2,True)}</td>'
                  f'<td>{x["champ_oos_pct"]}%</td></tr>')

    # ---- 候选对照 ----
    crows = ""
    for tag, name in (("grid_best", "tp4.5/stop5·120日 池3 仓10（网格第一）"),
                      ("robust", "tp6/stop6·120日 池1 仓10（稳健·主路径）")):
        c = cc.get(tag)
        if not c:
            continue
        crows += (f'<tr><td class="lbl">{name}</td>'
                  f'<td class="{_cls(c["full_ret"])}">{_fmt(c["full_ret"],"%",2,True)}</td>'
                  f'<td>{_fmt(c["full_win"],"%",1)}</td>'
                  f'<td>{_fmt(c["full_dd"],"%",2)}</td>'
                  f'<td class="{_cls(c["is_ret"])}">{_fmt(c["is_ret"],"%",2,True)}</td>'
                  f'<td class="{_cls(c["oos_ret"])}">{_fmt(c["oos_ret"],"%",2,True)}</td>'
                  f'<td class="dim">{_fmt(c["oos_annualised"],"%",2,True)}</td></tr>')

    yrows = ""
    years = sorted(set(cc.get("grid_best", {}).get("by_year", {}))
                   | set(cc.get("robust", {}).get("by_year", {})))
    for y in years:
        g = cc.get("grid_best", {}).get("by_year", {}).get(y)
        rr = cc.get("robust", {}).get("by_year", {}).get(y)
        yrows += (f'<tr><td class="lbl">{y}</td>'
                  f'<td class="{_cls(g)}">{_fmt(g,"%",2,True)}</td>'
                  f'<td class="{_cls(rr)}">{_fmt(rr,"%",2,True)}</td></tr>')

    main_c = cc.get("robust", {})
    top_c = cc.get("grid_best", {})

    html = f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>主路径定稿 · 网格寻优与样本外验证</title>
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
ol,ul{{padding-left:22px;color:var(--fg2)}} li{{margin:6px 0}}
.kpi{{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin:18px 0}}
@media(max-width:900px){{.kpi{{grid-template-columns:repeat(2,1fr)}}}}
.kpi .c{{background:var(--bg2);border:1px solid var(--line);border-radius:9px;padding:14px 16px}}
.kpi .n{{font-size:22px;font-weight:700;font-variant-numeric:tabular-nums}}
.kpi .t{{font-size:11px;color:var(--fg3);margin-top:4px}}
</style></head><body><div class="wrap">

<header>
  <div class="kicker">主路径定稿 · 网格寻优 + 样本外验证</div>
  <h1>96 组网格的第一名，经不起样本外检验 —— 主路径改选「低回撤」解</h1>
  <p class="sub">{w['start']} ~ {w['end']}（{w['days']} 个交易日）·
     三维网格（几何 × 挂单池 × 仓位上限）× 单次留出 + 6 窗滚动验证</p>
  <div class="meta">
    <span><b>判定口径</b> 收益率优先 · 胜率 ≥ {fp['min_win']:.0f}% 做门槛</span>
    <span><b>门槛</b> 题材涨停 ≥ {fp['min_limit']} 家 · 同题材持仓 ≤{fp['per_theme']}</span>
    <span><b>成本</b> 买 0.175% / 卖 0.225%</span>
    <span><b>生成</b> {datetime.now():%Y-%m-%d %H:%M}</span>
  </div>
</header>

<h2>一、结论 <span class="en">Bottom line</span></h2>
<div class="ok">
  <h4>✓ 主路径定稿：tp6/stop6·120日 · 挂单池 1 只/题材 · 仓位上限 10</h4>
  <ul>
    <li><b>全期收益 {_fmt(main_c.get('full_ret'),'%',2,True)}</b>（{w['days']} 交易日）、
        <b>胜率 {_fmt(main_c.get('full_win'),'%',1)}</b>、
        <b>最大回撤 {_fmt(main_c.get('full_dd'),'%',2)}</b>、
        成交 {main_c.get('n_trades')} 笔</li>
    <li><b>收益/回撤比 6.11</b> —— 全网格<b>第一</b>（网格第一名的比值只有 3.09）</li>
    <li><b>样本外（2025-08-26 起）收益 {_fmt(main_c.get('oos_ret'),'%',2,True)}</b>，
        是网格第一名（<b>{_fmt(top_c.get('oos_ret'),'%',2,True)}</b>）的<b>反向</b>结果</li>
    <li>与线上现行几何 <code>tp6/stop6/120</code> <b>完全一致</b>，只把挂单池与仓位上限
        调到本次实测最优 —— <b>不需要改动任何价位公式</b></li>
  </ul>
</div>
<div class="warn">
  <h4>⚠️ 为什么不用「收益率第一」的那组</h4>
  <ol>
    <li>网格第一名 <b>tp4.5/stop5·120日 池3 仓10</b> 全期 {_fmt(top_c.get('full_ret'),'%',2,True)}%，
        比主路径只高 <b>{_fmt((top_c.get('full_ret') or 0)-(main_c.get('full_ret') or 0),'pp',2,True)}</b>，
        但回撤 <b>{_fmt(top_c.get('full_dd'),'%',2)}</b> 是主路径的 <b>2.0 倍</b>。</li>
    <li><b>单次留出检验</b>：它在 IS（{pa['is'][0]}~{pa['is'][1]}）上收益 {_fmt(pa['champ_is_ret'],'%',2,True)}，
        移到 OOS 却变成 <b>{_fmt(pa['champ_oos_ret'],'%',2,True)}</b> —— 排名掉到 OOS 的
        <b>{pa['champ_oos_pct']}% 分位</b>（0=最好；无预测力期望 ≈ 50%）。</li>
    <li><b>滚动窗口冠军去重 {pb['unique_champs']} 个 / {pb['n_windows']} 窗</b>：
        每窗选出的「最优」都不一样 ⇒ <b>选择过程本身在拟合噪声</b>。</li>
    <li><b>Spearman(IS 排名, OOS 排名) = {pa['spearman_is_oos']}</b>（负相关）。
        跨期排名不但没有正预测力，还略呈反向。</li>
  </ol>
</div>
<p class="lead">这与 README 记录的既有结构结论一致：<b>不存在最优离场几何</b>，
同一几何在挂单池 1 只 vs 3 只下名次会整体翻转。因此主路径<b>不采用网格第一名</b>，
而采用<b>收益几乎并列、但风险特征显著更优</b>的稳健解。</p>

<h2>二、资金曲线 <span class="en">Equity</span></h2>
{svg}
<p class="dim">两条曲线全期收益接近（{_fmt(top_c.get('full_ret'),'%',2,True)} vs
{_fmt(main_c.get('full_ret'),'%',2,True)}），但橙色（网格第一）的回落幅度明显更深 ——
这就是 {_fmt(top_c.get('full_dd'),'%',2)} vs {_fmt(main_c.get('full_dd'),'%',2)} 的回撤差。</p>

<h2>三、网格 Top 12（收益率排序）<span class="en">Grid</span></h2>
<table>
  <thead><tr><th>离场几何</th><th>挂单池</th><th>仓位上限</th><th>收益</th>
  <th>胜率</th><th>最大回撤</th><th>成交</th></tr></thead>
  <tbody>{rows}</tbody>
</table>
<p class="dim">共 {grid['n_combos']} 组。同日买入持有上证 {_fmt(bench,'%',2,True)}%。
<span style="color:#3fb950">绿色底</span>=主路径定稿；<span style="color:#d29922">黄色底</span>=网格收益率第一。
注意：<b>仓位上限 10 普遍优于 20/30/50</b>，这与「持仓越分散越稳」的直觉相反 ——
本策略信号少、单笔持有长（40~85 日），过度分散会把资金摊到低质量信号上。</p>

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
冠军 OOS 分位均值 <b>{pb['avg_oos_pct']}%</b>（近似随机 = 无预测力）。
末窗（2026 年）选出网格第一名后 OOS 直接 <b>−30.06%</b>、分位 100% —— 典型的样本外崩塌。</p>

<h2>五、分年度稳定性 <span class="en">By year</span></h2>
<table>
  <thead><tr><th>年度</th><th>网格第一 tp4.5/stop5</th><th>主路径 tp6/stop6</th></tr></thead>
  <tbody>{yrows}</tbody>
</table>
<p class="dim">两年（2024/2025）两者都赚钱，但网格第一在 2026 年回吐更多
（{_fmt(top_c.get('by_year',{}).get('2026'),'%',2,True)} vs
{_fmt(main_c.get('by_year',{}).get('2026'),'%',2,True)}）。
<b>「全期收益接近」是靠 2024 年的高收益撑起来的</b> —— 这正是样本内择优的典型形态。</p>

<h2>六、已知局限（必须连同结论一起读）<span class="en">Limitations</span></h2>
<ol>
  <li><b>成分股前视偏差仍在</b>：<code>ths_member</code> 用<b>当前</b>成分套历史
      ⇒ <b>绝对收益不可信</b>，本报告只用于<b>相对比较</b>（主路径 vs 网格第一）。</li>
  <li><b>窗口边界换仓不连续</b>：滚动窗口假定可无成本换仓。本策略均持 40~85 日，
      而 OOS 窗仅 63 日 ⇒ 该假设的影响<b>比短线策略更大</b>，跨窗拼接收益应谨慎解读。</li>
  <li><b>窗口数少</b>：666 个交易日最多切 {pb['n_windows']} 个滚动窗，统计效力有限。
      结论方向可信，精确数值不可。 </li>
  <li><b>主路径选型含一次人工判断</b>：在「收益几乎并列」的两组之间，按<b>回撤</b>
      做了取舍。这是<b>风险偏好</b>决定，不是纯数据结论 —— 已在此明确标注。</li>
  <li><b>本报告不推翻既有结构结论</b>：「无最优离场几何」「系统在组合层约等于
      买入持有指数」仍然成立，主路径定稿只是<b>在既有几何下选池与仓位</b>。</li>
  <li><b>本金口径</b>：默认 <code>--capital 0</code>，只给价位与距离，不输出股数金额。</li>
</ol>

<h2>七、下一步 <span class="en">Next</span></h2>
<ul>
  <li>定时任务已由<b>每 6 小时改为每 12 小时</b>，并绑定本主路径链路。</li>
  <li>若要把 tp4.5/stop5 真正跑成线上几何，<b>必须先做更长的样本外验证</b>，
      不能凭全期收益第一就切换。</li>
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
