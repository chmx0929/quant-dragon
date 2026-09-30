#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""滚动窗口样本外检验报告。

输入： data/backtest/walkforward_<start>_<end>.json（由 scripts/backtest_walkforward.py 产出）
产出： reports/walkforward-<today>.html

CSS 与折线图组件直接复用 build_portfolio_report（同一套视觉语言，避免两处漂移）。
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

SRC = DATA_DIR / "backtest" / "walkforward_20240101_20260929.json"
OUT_DIR = ROOT / "reports"

BLUE, RED, GREEN, AMBER, MUTE, PURPLE = ("#58a6ff", "#f85149", "#3fb950",
                                         "#d29922", "#8b949e", "#bc8cff")


def _sign(v: float) -> str:
    cls = "hl-green" if v > 0 else ("hl-red" if v < 0 else "")
    return f'<span class="{cls}">{v:+.2f}%</span>' if cls else f"{v:+.2f}%"


def render(d: dict) -> str:
    roll = d["rolling"]
    s = roll["summary"]
    pl = roll["placebo"]
    ho = d["holdout"]["by_criterion"]
    wins = roll["windows"]
    n = d["n_configs"]

    sel = s["wf_selection"]
    once = s["wf_selected_once"]
    fixed = s["wf_fixed_no_selection"]
    med = s["wf_median"]
    bch = s["wf_benchmark"]
    period = s["oos_period"]

    # 滚动窗口表格
    wrows = []
    for w in wins:
        beat_med = w["oos_return_pct"] > w["oos_median_pct"]
        beat_bch = w["oos_return_pct"] > w["oos_benchmark_pct"]
        wrows.append(
            f'<tr><td class="mono">W{w["window"]}</td>'
            f'<td class="mono">{w["is"][0]}~{w["is"][1]}</td>'
            f'<td class="mono">{w["oos"][0]}~{w["oos"][1]}</td>'
            f'<td class="mono">{w["chosen"]}</td>'
            f'<td class="num">{w["oos_return_pct"]:+.2f}%</td>'
            f'<td class="num {"hl-green" if w["oos_pct_rank"] >= 50 else "hl-red"}">'
            f'{w["oos_pct_rank"]:.0f}%</td>'
            f'<td class="num">{w["oos_median_pct"]:+.2f}%</td>'
            f'<td class="num">{w["oos_benchmark_pct"]:+.2f}%</td>'
            f'<td>{"✔" if beat_med else "✘"} / {"✔" if beat_bch else "✘"}</td>'
            f'<td class="num">{w["spearman_is_oos"]:+.3f}</td></tr>')

    # 协议 A 两套准则
    arows = []
    for k, cn in (("calmar", "IS Calmar 最大"), ("return", "IS 总收益最大")):
        h = ho[k]
        arows.append(
            f'<tr><td>{cn}</td><td class="mono">{h["chosen"]}</td>'
            f'<td class="num">#{h["is_rank"]}</td>'
            f'<td class="num {"hl-green" if h["oos_return_pct"] > 0 else "hl-red"}">'
            f'{h["oos_return_pct"]:+.2f}%</td>'
            f'<td class="num">#{h["oos_rank"]} / {h["oos_pct_rank"]:.0f}%</td>'
            f'<td class="num">{h["oos_median_pct"]:+.2f}%</td>'
            f'<td class="num">{h["oos_benchmark_pct"]:+.2f}%</td>'
            f'<td class="num">{h["spearman_is_oos"]:+.3f}</td></tr>')

    # 旋钮维度
    dimrows = []
    DIM_CN = {"source": "候选源", "max_pos": "最大持仓", "per_theme": "题材敞口",
              "stop_loss": "止损", "allowed_regimes": "环境开关"}
    for dim, v in s["dim_analysis"].items():
        stable = v["distinct"] == 1
        dimrows.append(
            f'<tr><td>{DIM_CN.get(dim, dim)}</td>'
            f'<td class="num">{v["distinct"]} 种</td>'
            f'<td class="mono">{", ".join(v["values"])}</td>'
            f'<td>{"<span class=\'pill p-ok\'>跨期一致 → 结构结论</span>" if stable else "<span class=\'pill p-bad\'>每窗都在变 → 噪声</span>"}</td></tr>')

    # 安慰剂分布：用文字条形图
    def bar(v, lo, hi, width=28):
        k = int(round(width * (v - lo) / (hi - lo))) if hi > lo else 0
        k = max(0, min(width, k))
        return "█" * k + "·" * (width - k)

    pl_lo = min(pl["ret_mean_pct"] - 10, pl["actual_ret_pct"], 0)
    pl_hi = max(pl["ret_p95_pct"] + 8, pl["actual_ret_pct"] + 5)
    placebo_bars = "".join(
        f'<tr><td>{lab}</td><td class="num">{val:+.2f}%</td>'
        f'<td class="mono" style="color:{col}">{bar(val, pl_lo, pl_hi)}</td></tr>'
        for lab, val, col in (
            ("随机选择 · 均值", pl["ret_mean_pct"], MUTE),
            ("随机选择 · 中位", pl["ret_median_pct"], MUTE),
            ("随机选择 · 95 分位", pl["ret_p95_pct"], AMBER),
            ("★ 每窗重选（实际）", pl["actual_ret_pct"], BLUE),
            ("★ 选一次（实际）", once["return_pct"], GREEN),
        ))

    chart = _svg([
        (f"选一次（{s['wf_selected_once_label'].split('|')[0].strip()}，无后见之明）",
         d["once_curve"], GREEN),
        ("每窗重选", d["wf_curve"], BLUE),
        ("买入持有上证", d["bench_curve"], MUTE),
    ], d["wf_dates"], w=1064, h=340) if d.get("wf_dates") else ""

    return f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>滚动窗口样本外检验 — Quant-Dragon</title><style>{CSS}</style></head><body><div class="wrap">
<header>
  <div class="kicker">walk-forward validation</div>
  <h1>「72 配置择优」到底有没有预测力？</h1>
  <div class="sub">把选择与验证在时间上分开：只用过去的信息挑配置，原封不动应用到未来。</div>
  <div class="meta">
    <span><b>数据</b> {d["source"]}</span>
    <span><b>窗口</b> IS {d["params"]["is_len"]} 日 / OOS {d["params"]["oos_len"]} 日 / 步长 {d["params"]["step"]}</span>
    <span><b>配置数</b> {n}</span>
    <span><b>OOS 全程</b> {period[0]}~{period[1]}（{s["oos_days"]} 日）</span>
    <span><b>生成</b> {datetime.now().strftime("%Y-%m-%d %H:%M")}</span>
  </div>
</header>

<div class="note hot"><span class="t">一句话结论：择优没有预测力，而且「反复重选」是负贡献</span>
在完全未参与选择的样本外区间（{period[0]}~{period[1]}），
<b>选一次、永不重选</b> 得到 {_sign(once["return_pct"])}，
而 <b>每 63 个交易日重新择优</b> 只有 {_sign(sel["return_pct"])} ——
<b>少了 {once["return_pct"] - sel["return_pct"]:.2f}pp</b>。
同期买入持有上证 {_sign(bch["return_pct"])}，配置中位数 {_sign(med["return_pct"])}。
<b>频繁重选不是"更及时"，是把噪声当成信号来回交易。</b>
</div>

<div class="grid g4">
  <div class="card"><div class="k">选一次（无后见之明）</div>
    <div class="v hl-green">{once["return_pct"]:+.2f}%</div>
    <div class="d">回撤 {once["max_drawdown_pct"]}% · Calmar {once["calmar"]}</div></div>
  <div class="card"><div class="k">每窗重选</div>
    <div class="v">{sel["return_pct"]:+.2f}%</div>
    <div class="d">回撤 {sel["max_drawdown_pct"]}% · Calmar {sel["calmar"]}</div></div>
  <div class="card"><div class="k">买入持有上证</div>
    <div class="v">{bch["return_pct"]:+.2f}%</div>
    <div class="d">回撤 {bch["max_drawdown_pct"]}% · 无前视偏差</div></div>
  <div class="card"><div class="k">配置中位数</div>
    <div class="v hl-red">{med["return_pct"]:+.2f}%</div>
    <div class="d">72 个配置里 <b>一半</b> 跑不过它</div></div>
</div>

<h2>一、三种「选择策略」的样本外对照 <span class="en">protocol comparison</span></h2>
<div class="lead">同一段 OOS 区间、同一批 72 个配置，唯一区别是**怎么决定用哪个配置**。</div>
<table>
  <thead><tr><th>协议</th><th>含义</th><th>OOS 收益</th><th>相对基准</th></tr></thead>
  <tbody>
    <tr><td><span class="pill p-ok">选一次</span></td>
      <td>只用<b>第 1 个 IS 窗口</b>（{wins[0]["is"][0]}~{wins[0]["is"][1]}）挑一次，
        之后 6 个 OOS 窗口一直用它 —— <b>与全部 OOS 零重叠</b></td>
      <td class="num hl-green"><b>{once["return_pct"]:+.2f}%</b></td>
      <td>{_sign(round(once["return_pct"] - bch["return_pct"], 2))}</td></tr>
    <tr><td><span class="pill p-warn">每窗重选</span></td>
      <td>每 63 日按最新 IS 重新择优（已实现的结果就是这条）</td>
      <td class="num"><b>{sel["return_pct"]:+.2f}%</b></td>
      <td>{_sign(round(sel["return_pct"] - bch["return_pct"], 2))}</td></tr>
    <tr><td><span class="pill p-bad">后见最优固定</span></td>
      <td>用<b>全样本</b>挑出的冠军固定不动 —— <b>有后见之明，不可外推</b>，此处仅作上界参考</td>
      <td class="num">{fixed["return_pct"]:+.2f}%</td>
      <td>{_sign(round(fixed["return_pct"] - bch["return_pct"], 2))}</td></tr>
    <tr><td><span class="pill p-mute">闭眼随机</span></td>
      <td>每窗随便抽一个配置（2000 次模拟的均值）</td>
      <td class="num">{pl["ret_mean_pct"]:+.2f}%</td>
      <td>{_sign(round(pl["ret_mean_pct"] - bch["return_pct"], 2))}</td></tr>
    <tr><td><span class="pill p-mute">配置中位数</span></td>
      <td>不做任何选择，取每窗 72 个配置的中位收益</td>
      <td class="num">{med["return_pct"]:+.2f}%</td>
      <td>{_sign(round(med["return_pct"] - bch["return_pct"], 2))}</td></tr>
  </tbody>
</table>
<div class="note warnc"><span class="t">为什么「选一次」比「每窗重选」高出一倍</span>
看下面这张旋钮表就明白了 —— <b>每窗重选，实际上只在「最大持仓」这一个噪声维度上抖动</b>，
其余 4 个维度 6 个窗口选出来<b>完全一样</b>。所以"重选"带来的不是新信息，而是
在 5/10/20 之间来回跳：W3 跳到了仓 20，那个窗口 OOS 只有 {wins[2]["oos_return_pct"]:+.2f}%（分位 {wins[2]["oos_pct_rank"]:.0f}%），
是全场最差之一。
</div>

<h2>二、★ 选中的配置在哪些维度上变过 <span class="en">dimension stability</span></h2>
<div class="lead">这是本轮问题的核心：把 5 个旋钮拆开，看哪些是<b>跨期稳定的结构结论</b>，哪些是<b>拟合出来的噪声</b>。</div>
<table>
  <thead><tr><th>旋钮</th><th>6 个窗口里的取值数</th><th>具体取值</th><th>判定</th></tr></thead>
  <tbody>{''.join(dimrows)}</tbody>
</table>
<div class="note good"><span class="t">这才是可以带走的结论</span>
<b>4 个维度 6 个窗口选出 100% 一致</b>（候选源=B0 旧 3 条 / 题材敞口=1 / 止损=无 / 环境=仅 up+range），
说明它们不是过拟合，是<b>结构性结论</b> —— 与组合层报告的「旋钮边际」完全互证。
<br>而 <b>最大持仓</b> 在 5/10/20 间变了 3 种，且组合层早已显示它与收益<b>无单调关系</b>。
⇒ <b>「择优」的收益几乎全部来自那 4 个结构维度，而它们在第一次 IS 就定下来了。</b>
</div>

<h2>三、逐窗明细 <span class="en">by window</span></h2>
<div class="lead">末两列：是否跑赢同窗中位数 / 基准；最后一列是 IS 排名与 OOS 排名的 Spearman 相关（无预测力期望 ≈ 0）。</div>
<table>
  <thead><tr><th>窗口</th><th>IS 区间</th><th>OOS 区间</th><th>IS 冠军</th>
    <th>OOS 收益</th><th>OOS 分位</th><th>中位</th><th>基准</th><th>跑赢中位/基准</th><th>ρ(IS,OOS)</th></tr></thead>
  <tbody>{''.join(wrows)}</tbody>
</table>
<div class="grid g4">
  <div class="card"><div class="k">OOS 平均分位</div>
    <div class="v">{s["oos_pct_rank_mean"]:.1f}%</div>
    <div class="d">无预测力期望 <b>50%</b>；区间 {s["oos_pct_rank_min"]:.0f}%~{s["oos_pct_rank_max"]:.0f}%（波动极大）</div></div>
  <div class="card"><div class="k">Spearman 均值</div>
    <div class="v">{s["spearman_mean"]:+.3f}</div>
    <div class="d">无预测力期望 <b>0</b>；n={n} 时标准误 ≈ 0.119</div></div>
  <div class="card"><div class="k">跑赢同窗中位数</div>
    <div class="v">{s["n_windows_beat_median"]}/{s["n_windows"]}</div>
    <div class="d">跑赢基准 {s["n_windows_beat_benchmark"]}/{s["n_windows"]}</div></div>
  <div class="card"><div class="k">冠军配置种类</div>
    <div class="v">{s["n_distinct_chosen"]} 种</div>
    <div class="d">6 个窗口里换了 {s["n_distinct_chosen"] - 1} 次（只在仓位数上）</div></div>
</div>

<h2>四、单次留出协议（交叉验证） <span class="en">holdout</span></h2>
<div class="lead">前 {d["params"]["holdout_frac"]:.0%} 交易日做 IS，切分点 {d["holdout"]["cut_date"]}，其后全部做 OOS。</div>
<table>
  <thead><tr><th>IS 择优准则</th><th>选中配置</th><th>IS 排名</th><th>OOS 收益</th>
    <th>OOS 排名/分位</th><th>OOS 中位</th><th>OOS 基准</th><th>ρ(IS,OOS)</th></tr></thead>
  <tbody>{''.join(arows)}</tbody>
</table>
<div class="note hot"><span class="t">单次留出比滚动更难看</span>
两套准则（Calmar / 总收益）选出的<b>是同一个配置</b>，它在 OOS 拿到
{ho["calmar"]["oos_pct_rank"]:.0f}% 分位（在 72 个里排第 {ho["calmar"]["oos_rank"]}），
听起来不错 —— 但<b>收益是 {ho["calmar"]["oos_return_pct"]:+.2f}%，仍然是负的</b>，
而且 <b>跑输基准（{ho["calmar"]["oos_benchmark_pct"]:+.2f}%）</b>。
<br>原因：那段 OOS 里 <b>只有 {ho["calmar"]["oos_n_positive"]}/{n} 个配置是正收益</b>，
"排在前 12%" 只是"亏得比同行少"。<b>分位高 ≠ 会赚钱</b> —— 这正是组合层报告说过的：
在一个中位数亏损的池子里，比较只能告诉你谁亏得少。
</div>

<h2>五、安慰剂检验：随机选配置会怎样 <span class="en">placebo</span></h2>
<div class="lead">{pl["n"]} 次模拟，每次在每窗随机抽一个配置（种子 {pl["seed"]}），看真实选择落在什么位置。</div>
<table>
  <thead><tr><th>方案</th><th>拼接收益</th><th>分布位置</th></tr></thead>
  <tbody>{placebo_bars}</tbody>
</table>
<div class="grid g3">
  <div class="card"><div class="k">收益 vs 随机</div>
    <div class="v">{pl["actual_ret_pct"]:+.2f}%</div>
    <div class="d">随机均值 {pl["ret_mean_pct"]:+.2f}% → 单侧 <b>p = {pl["actual_ret_p_value"]}</b>
      （随机选有 {pl["actual_ret_p_value"]:.1%} 的机会做得一样好）</div></div>
  <div class="card"><div class="k">平均分位 vs 随机</div>
    <div class="v">{pl["actual_pct"]:.1f}%</div>
    <div class="d">随机均值 {pl["pct_mean"]:.1f}% → 单侧 <b>p = {pl["actual_pct_p_value"]}</b>
      <b>不显著</b></div></div>
  <div class="card"><div class="k">结论</div>
    <div class="v">边缘</div>
    <div class="d">"每窗重选"比随机好一点点（p={pl["actual_ret_p_value"]}），
      但<b>比"选一次"差得多</b> ⇒ 有价值的是<b>第一次的选择</b>，不是反复选</div></div>
</div>

<h2>六、资金曲线 <span class="en">equity</span></h2>
{chart}
<div class="lead">三条线同一个起点（{period[0]} = 100）。绿线 = 选一次且永不重选，
蓝线 = 每 63 日重选，灰线 = 买入持有上证。</div>

<h2>七、结论与行动 <span class="en">conclusions</span></h2>
<table>
  <thead><tr><th>优先级</th><th>结论</th><th>依据</th></tr></thead>
  <tbody>
    <tr><td><span class="pill p-bad">推翻</span></td>
      <td><b>废止「定期重新网格择优」这个做法 itself</b></td>
      <td>每窗重选 {sel["return_pct"]:+.2f}% &lt; 选一次 {once["return_pct"]:+.2f}%（差 {once["return_pct"] - sel["return_pct"]:.2f}pp）。
        重选只在<b>无单调关系的噪声维度</b>（最大持仓）上抖动。</td></tr>
    <tr><td><span class="pill p-ok">采纳</span></td>
      <td><b>用「结构结论」定配置，一次定死</b>：
        B0 旧 3 条门槛 + 题材敞口 1 + 无止损 + 仅 up/range</td>
      <td>4 个维度在 6 个独立 IS 窗口里<b>100% 一致</b>，且与组合层「旋钮边际」互证。
        最大持仓取 5（单票风险预算，非数据择优）。</td></tr>
    <tr><td><span class="pill p-warn">限制</span></td>
      <td><b>不要据此认为策略跑赢基准</b></td>
      <td>见下节「已知局限」第 1 条：策略侧有成分股前视偏差，基准侧没有 ⇒
        {once["return_pct"]:+.2f}% vs {bch["return_pct"]:+.2f}% 的差距<b>不可信</b>。</td></tr>
    <tr><td><span class="pill p-info">保留</span></td>
      <td><b>「择优无预测力」这个否定结论是可用的</b></td>
      <td>它不依赖前视偏差 —— 前视偏差会<b>同时抬高</b>所有配置，不改变配置间的排序。
        所以「重选有害」这个<b>相对</b>结论成立。</td></tr>
    <tr><td><span class="pill p-purple">下一步</span></td>
      <td>把精力从「调参数」转到<b>「降波动」</b></td>
      <td>组合层已证明拖累 = σ²/2 是唯一的数学杠杆点。参数这一维已经被榨干了。</td></tr>
  </tbody>
</table>

<div class="note purple"><span class="t">与组合层「止损专题」的衔接（本轮新增）</span>
上表「无止损」这个维度在 6 个 IS 窗口里也 100% 一致。组合层报告第六节做了控制变量实验后给出的分级结论是：
<b>「固定百分比止损有害」可以采信</b>（三仓位方向一致），但
<b>「线上那套 ATR 结构止损该不该用」证据不足</b>（5 仓/10 仓为负、20 仓翻正，同一个旋钮改变符号）。
<br>本报告的窗口里没有单独测 ATR 止损，所以<b>不要把这里的「无止损」直接读成"线上该关掉 ATR 止损"</b>——
它只说明<b>在 72 路网格的择优语境下，止损这个维度没有被选出稳定优势</b>。
</div>

<div class="note warnc"><span class="t">操作提示：候选清单是无序的，不要按顺序读</span>
本系统自 2026-09-30 起，低吸候选池已改为<b>确定性抽样（<code>quant.screen.sampling.stable_sample</code>）</b>，
不再按 <code>candidate_score</code> 排序取 Top。但候选清单仍按 <code>ts_code</code> <b>升序</b>输出，
人工阅读时<b>极易误以为"第一条最好"</b>——<b>它没有这个含义</b>。
<br><b>判断优先级请用「盈亏比 <code>rr_ratio</code>」与「<code>feasible</code> 是否可执行」</b>，
<code>candidate_score</code> 只是"它为什么出现在这里"的解释标签。
依据：组合层报告第四节实测，按分数取 Top-N 的选股增量在三个候选源上<b>全部为负</b>且随集中度单调恶化。
</div>

<h2>八、已知局限 <span class="en">limitations</span></h2>
<div class="note hot"><span class="t">1. ★ 成分股前视偏差（最严重，且无法在本框架内修复）</span>
回测用 <code>ths_member</code> 的<b>当前</b>成分套到 2024 年历史：已退出的成分被剔除、
新纳入的被追溯。<b>策略侧受此影响，基准（上证）不受影响。</b>
所以本报告里一切「策略 vs 基准」的<b>绝对</b>比较（包括 {once["return_pct"]:+.2f}% vs {bch["return_pct"]:+.2f}%）
<b>都不可信</b>。可用的只有<b>相对结论</b>（配置之间谁好谁差、重选 vs 不选），
因为前视偏差是<b>系统性同向</b>的，不改变配置间排序。
彻底修复需要成分股历史快照。
</div>
<div class="note warnc"><span class="t">2. 切换配置时持仓不连续</span>
窗口边界处假定可以无成本换仓。持仓期 ≤ 5 日、窗口 ≥ 63 日，影响小但不为零。
「每窗重选」这条路径因此<b>被轻度高估</b>——但它的结论是"更差"，方向上不利于我们的结论，故不影响判断。
</div>
<div class="note warnc"><span class="t">3. 窗口数只有 {s["n_windows"]} 个，且 OOS 收益彼此相关</span>
665 个交易日最多切 {s["n_windows"]} 个不重叠 OOS 窗口（每窗 63 日），
<b>统计效力很低</b>。OOS 窗口本身不重叠，但同一段市场风格会同时影响相邻窗口 ⇒
"跑赢中位 4/6"这类计数的方差很大，不能当独立样本看待。
这也是为什么本报告用<b>拼接后的单一 OOS 路径</b>作为主要证据，而不是逐窗计票。
</div>
<div class="note"><span class="t">4. IS 窗口高度重叠</span>
滚动步长 63 日 &lt; IS 长度 250 日 ⇒ 相邻 IS 窗口重叠 187 日。
这会让「6 个窗口选出的配置一致」显得比实际更可信。
但注意：<b>4 个维度的一致性是 100%，即使按最保守的方式看也太强了</b>，
不可能由重叠造成；而 Spearman 均值 {s["spearman_mean"]:+.3f} 才可能被重叠抬高
（p={pl["actual_pct_p_value"]}，本来就不显著）。
</div>
<div class="note"><span class="t">5. 「选一次」也只用了一次 72 路选择</span>
用第 1 个 IS 窗口挑冠军，仍是在 72 个里选最大 —— 存在<b>多重比较</b>成分。
它之所以可信，不是因为"选得好"，而是因为选出的那 4 个维度
<b>事先就被组合层的边际分析独立支持</b>。
若把 max_pos 也从数据里"选"，就又会掉回噪声。
</div>
<div class="note hot"><span class="t">6. 本报告不构成投资建议</span>
所有收益率为历史统计，且带上述前视偏差，不构成任何未来收益承诺。
</div>

<footer>
  <span>滚动窗口样本外检验 · IS {d["params"]["is_len"]} / OOS {d["params"]["oos_len"]} / 步长 {d["params"]["step"]}</span>
  <span class="mono">{SRC.name} · {n} 个配置</span>
</footer>
</div></body></html>
"""


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    if not SRC.exists():
        print(f"[wf-report] 缺少输入：{SRC}", file=sys.stderr)
        return 1
    d = json.loads(SRC.read_text(encoding="utf-8"))
    for k in ("rolling", "holdout", "wf_curve", "once_curve", "bench_curve", "wf_dates"):
        if k not in d:
            print(f"[wf-report] 输入缺少字段 {k}", file=sys.stderr)
            return 1
    body = render(d)
    # 断言要在剔除 <style> 之后做 —— CSS 里合法存在 `}}`（嵌套花括号的媒体查询），
    # 直接对全文断言会误报。这里检查的是「有没有没被替换掉的 f-string 占位符」。
    import re as _re
    content = _re.sub(r"<style>.*?</style>", "", body, flags=_re.S)
    assert "{{" not in content and "}}" not in content, "存在未解析占位符"
    for kw in ("选一次", "每窗重选", "安慰剂", "已知局限", "成分股前视偏差"):
        assert kw in body, f"缺少关键内容：{kw}"
    out = OUT_DIR / f"walkforward-{datetime.now().strftime('%Y%m%d')}.html"
    out.write_text(body, encoding="utf-8")
    print(f"[wf-report] → {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
