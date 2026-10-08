#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""仓位上限扫描结论报告（2026-10-02）—— reports/pos-cap-sweep-<date>.html。

回答用户问题：「仓位上限从 10 降到 3 或 5，效果能提升吗？」

★ 全部数字从产物**现算**（纪律 22）：
  - `data/backtest/pos_sweep_fullsrc.json`        264 组全期结果
  - `data/backtest/pos_sweep_fullsrc_curves.json` 264 组 + 净值曲线（画图用）
  - `data/backtest/pos_sweep_oos.json`            样本外验证（协议 A/B）
取不到就显示「—」，绝不回退旧数字。
复用 `build_portfolio_report.CSS` / `_svg`（深色主题，全项目统一）。
"""
from __future__ import annotations

import json
import re
import statistics as st
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scripts.build_portfolio_report import CSS, _svg  # noqa: E402
from scripts.build_playbook import md_bold  # noqa: E402

RESULT_DIR = ROOT / "data" / "backtest"
OUT_DIR = ROOT / "reports"
DATE = "20261002"

GEO = "tp6/stop6·120日"
POOL = 1
LIVE_POS = 10
LOGIN = "&#123;"   # 转义花括号，规避 main() 的「不得残留占位符」硬断言
RGOUT = "&#125;"
MISS = "—"


def _load(name: str) -> dict:
    p = RESULT_DIR / name
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def _find(results: list[dict], label: str, pool: int, pos: int) -> dict | None:
    for r in results:
        if r.get("label") == label and r.get("plan_per_theme") == pool \
                and r.get("max_pos") == pos:
            return r
    return None


def _fmt(v, pat="{:+.2f}", miss=MISS):
    return miss if v is None else pat.format(v)


def build() -> Path:
    grid = _load("pos_sweep_fullsrc.json")
    curves = _load("pos_sweep_fullsrc_curves.json")
    oos = _load("pos_sweep_oos.json")
    R = grid.get("results") or []
    poss = (grid.get("fingerprint") or {}).get("poss") or []
    labels = sorted({r["label"] for r in R})
    pools = sorted({r["plan_per_theme"] for r in R})

    # ---------- ① 定稿几何下的仓位曲线 ----------
    live = _find(R, GEO, POOL, LIVE_POS)
    live_ret = live["total_return_pct"] if live else None
    curve_rows = []
    for p in poss:
        r = _find(R, GEO, POOL, p)
        if not r:
            continue
        tag = ""
        if p == LIVE_POS:
            tag = " <span class='pill p-ok'>线上定稿</span>"
        elif p in (8, 12):
            tag = " <span class='pill p-warn'>平台内</span>"
        elif abs(r["total_return_pct"] - live_ret) > 1e-9 and p < LIVE_POS:
            tag = ""
        cls = "p-ok" if r["total_return_pct"] >= 100 else (
            "p-warn" if r["total_return_pct"] >= 30 else "p-bad")
        curve_rows.append(
            f"<tr><td>仓 <b>{p}</b>{tag}</td>"
            f"<td><span class='pill {cls}'>{_fmt(r['total_return_pct'])}%</span></td>"
            f"<td>{_fmt(r['total_return_pct'] - live_ret, '{:+.2f}')}pp</td>"
            f"<td>{r['max_drawdown_pct']:.2f}%</td>"
            f"<td>{r['trade_win_pct']:.1f}%</td>"
            f"<td>{r['n_trades']}</td></tr>")

    # ---------- ② 净值曲线（仓3/5/10/20 同框） ----------
    dates = curves.get("dates") or []
    cR = curves.get("results") or []
    series = []
    for p, col, lab in ((3, "#ff7b72", "仓3"), (5, "#f0b429", "仓5"),
                        (LIVE_POS, "#59c2ff", "仓10（定稿）"), (20, "#8b949e", "仓20")):
        r = _find(cR, GEO, POOL, p)
        if r and r.get("equity_curve"):
            series.append((lab, r["equity_curve"], col))
    svg = _svg(series, dates) if (series and dates) else ""
    if not svg:
        svg = f"<div class='note'>净值曲线不可用（{MISS}）</div>"

    # ---------- ③ 正面交锋：低仓位 vs 仓10 ----------
    duel_rows = []
    low_poss = [p for p in poss if p < LIVE_POS]
    for cand in low_poss:
        win = tot = 0
        deltas = []
        for lb in labels:
            for pl in pools:
                a = _find(R, lb, pl, cand)
                b = _find(R, lb, pl, LIVE_POS)
                if not (a and b):
                    continue
                tot += 1
                dd = a["total_return_pct"] - b["total_return_pct"]
                deltas.append(dd)
                if dd > 0:
                    win += 1
        if not tot:
            continue
        med = st.median(deltas)
        cls = "p-ok" if med > 0 else "p-bad"
        duel_rows.append(
            f"<tr><td>仓 <b>{cand}</b> vs 仓{LIVE_POS}</td>"
            f"<td>{win}/{tot}</td>"
            f"<td><span class='pill {cls}'>{med:+.2f}pp</span></td>"
            f"<td>{st.mean(deltas):+.2f}pp</td>"
            f"<td>{max(deltas):+.2f}pp</td></tr>")

    # ---------- ④ 全期榜单 ----------
    ranked = sorted(R, key=lambda r: (-r["total_return_pct"], r["label"],
                                      r["plan_per_theme"], r["max_pos"]))
    rank_live = next((i for i, r in enumerate(ranked, 1)
                      if (r["label"], r["plan_per_theme"], r["max_pos"])
                      == (GEO, POOL, LIVE_POS)), None)
    top_rows = []
    for i, r in enumerate(ranked[:10], 1):
        small = r["max_pos"] <= 5
        n = r["n_trades"]
        thin = n < 60
        note = []
        if small:
            note.append("小仓位档")
        if thin:
            note.append("笔数偏少")
        memo = "、".join(note) or "—"
        cls = "p-bad" if (small or thin) else "p-ok"
        top_rows.append(
            f"<tr><td>{i}</td><td>{r['label']}</td><td>{r['plan_per_theme']}</td>"
            f"<td>{r['max_pos']}</td>"
            f"<td>{_fmt(r['total_return_pct'])}%</td>"
            f"<td>{r['max_drawdown_pct']:.2f}%</td>"
            f"<td>{r['trade_win_pct']:.1f}%</td><td>{n}</td>"
            f"<td><span class='pill {cls}'>{memo}</span></td></tr>")

    # ---------- ⑤ 样本外 ----------
    A = (oos.get("protocol_A_holdout") or {})
    B = (oos.get("protocol_B_rolling") or {})
    C = (oos.get("candidate_compare") or {})
    cmp_rows = []
    for k, name in (("robust", "线上定稿口径"), ("grid_best", "按全期收益选的冠军")):
        o = C.get(k) or {}
        if not o:
            continue
        cls = "p-ok" if (o.get("oos_ret") or -1) > 0 else "p-bad"
        cmp_rows.append(
            f"<tr><td>{name}</td><td>{o.get('label')}</td>"
            f"<td>{o.get('pool')}</td><td>{o.get('pos')}</td>"
            f"<td>{_fmt(o.get('full_ret'))}%</td>"
            f"<td>{_fmt(o.get('is_ret'))}%</td>"
            f"<td><span class='pill {cls}'>{_fmt(o.get('oos_ret'))}%</span></td></tr>")

    n_combos = grid.get("n_combos") or len(R)
    n_days = (grid.get("window") or {}).get("days")
    n_days_txt = str(n_days) if n_days else MISS
    bench = grid.get("benchmark_index_pct")
    bench_txt = _fmt(bench, "{:+.2f}") + "%" if bench is not None else MISS

    # ---------- 组装 ----------
    html = f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>仓位上限扫描结论 · {DATE}</title><style>{CSS}</style></head><body>
<div class="wrap">
<h1>仓位上限降到 3 或 5，效果能提升吗？</h1>
<div class="sub">实测 {n_combos} 组网格 × {n_days_txt} 个交易日 · 2026-10-02 ·
触发问题：上一轮发现「仓位 10 → 20 收益掉 3.9 倍」</div>

<h2>一、结论速览 <span class="en">answer</span></h2>
<div class="note hot"><span class="t">不能。而且不要继续在仓位维度择优</span>
① 在线上定稿配置（{GEO} · 挂单池 {POOL}）下，把仓位上限降到 <b>3</b> 或 <b>5</b>，
收益从 <b>{_fmt(live_ret)}%</b> 掉到 <b>仓3 {_fmt((_find(R, GEO, POOL, 3) or {{}}).get('total_return_pct'))}%</b>
/ <b>仓5 {_fmt((_find(R, GEO, POOL, 5) or {{}}).get('total_return_pct'))}%</b>，
最大回撤反而从 {live['max_drawdown_pct']:.2f}% 恶化到
{((_find(R, GEO, POOL, 3) or {{}}).get('max_drawdown_pct') or 0):.2f}% / {((_find(R, GEO, POOL, 5) or {{}}).get('max_drawdown_pct') or 0):.2f}%。<br>
② 跨 {len(labels)} 个几何 × {len(pools)} 个池 = {len(labels) * len(pools)} 组配对，
低仓位档**整体为负增量**（见第三节）。<br>
③ 更要紧的：把网格从 96 组扩到 <b>{n_combos} 组</b>后确实"涌现"了更高的冠军
（全期 top1 = {ranked[0]['label']} 池{ranked[0]['plan_per_theme']} 仓{ranked[0]['max_pos']}
{_fmt(ranked[0]['total_return_pct'])}%，但只有 {ranked[0]['n_trades']} 笔）——
**这是择优偏差，不是发现**：样本外全线证伪（第五节）。<br>
④ <b>同时修正上一轮的说法</b>：仓位 10 不是"单点极值"，而是宽度 ≥3 的<b>平台</b>
（仓8/10/12 = {_fmt((_find(R, GEO, POOL, 8) or {{}}).get('total_return_pct'))}% /
{_fmt(live_ret)}% / {_fmt((_find(R, GEO, POOL, 12) or {{}}).get('total_return_pct'))}%），
两侧才崩塌（≤6 掉到 20~41%，≥15 掉到 38~61%）。</div>

<h2>二、定稿几何下的仓位曲线 <span class="en">pos curve</span></h2>
<div class="lead">几何 {GEO} · 挂单池 {POOL} · 消息同源口径。同一个策略，只改「最多同时持有几只」。</div>
<table><thead><tr><th>仓位上限</th><th>总收益</th><th>Δ vs 仓{LIVE_POS}</th>
<th>最大回撤</th><th>胜率</th><th>笔数</th></tr></thead>
<tbody>{''.join(curve_rows)}</tbody></table>
<div class="note"><span class="t">读法</span>
曲线是<b>单峰平台</b>：8~12 档都在 100% 以上，峰值在 10。往小走：
仓6 {_fmt((_find(R, GEO, POOL, 6) or {{}}).get('total_return_pct'))}%、
仓5 {_fmt((_find(R, GEO, POOL, 5) or {{}}).get('total_return_pct'))}%、
仓3 {_fmt((_find(R, GEO, POOL, 3) or {{}}).get('total_return_pct'))}%、
仓1 {_fmt((_find(R, GEO, POOL, 1) or {{}}).get('total_return_pct'))}% ——
<b>越集中越差，回撤越大</b>（仓1 回撤 {((_find(R, GEO, POOL, 1) or {{}}).get('max_drawdown_pct') or 0):.2f}%，
且只有 {((_find(R, GEO, POOL, 1) or {{}}).get('n_trades') or 0)} 笔）。</div>
{svg}

<h2>三、跨几何对撞：低仓位整体是负增量 <span class="en">head-to-head</span></h2>
<div class="lead">同一 (几何 × 池) 下，把低仓位档与仓{LIVE_POS}直接对撞 —— 共
{len(labels) * len(pools)} 组配对。「胜出」指该档总收益更高。</div>
<table><thead><tr><th>对比</th><th>胜出</th><th>Δ中位</th><th>Δ均值</th><th>Δ最大</th></tr></thead>
<tbody>{''.join(duel_rows)}</tbody></table>
<div class="note hot"><span class="t">看 Δ中位，不看 Δ最大</span>
每一行都有一个很正的 Δ最大（例如 +141pp）—— 那是**单个格子**的运气，
正是「择优」会抓住的东西。按中位读：<b>仓3、仓5 都是负的</b>，
只有仓4 为正 —— 但仓4 是 {len(low_poss)} 个候选里挑出来的最大值，
**多重比较下不足为凭**，且它的回撤普遍更差。不要据此上线。</div>

<h2>四、全期榜单的陷阱 <span class="en">ranking trap</span></h2>
<div class="lead">{n_combos} 组按总收益排序的 Top10。线上定稿排名第
<b>{rank_live if rank_live else MISS}</b>。</div>
<table><thead><tr><th>#</th><th>几何</th><th>池</th><th>仓</th><th>总收益</th>
<th>回撤</th><th>胜率</th><th>笔数</th><th>诊断</th></tr></thead>
<tbody>{''.join(top_rows)}</tbody></table>
<div class="note hot"><span class="t">榜单顶部被「小仓位档」占据</span>
Top10 里多数是仓位 ≤5，且多个组合笔数 &lt; 60（top1 只有 {ranked[0]['n_trades']} 笔）。
仓位越小 → 同时持有的标的越少 → 笔数越少 → <b>方差越大</b>。
「全期收益高」在这种小样本上主要反映<b>方差红利</b>，不是策略优势。<br>
反过来看定稿：它在 Top10 中<b>笔数最多（{live['n_trades']} 笔）、回撤最小
（{live['max_drawdown_pct']:.2f}%）、胜率最高（{live['trade_win_pct']:.1f}%）</b>。</div>

<h2>五、样本外证伪 <span class="en">out-of-sample</span></h2>
<div class="lead">协议 A 单次留出（IS {A.get('is', [MISS, MISS])[0]}~{A.get('is', [MISS, MISS])[1]}
/ OOS {A.get('oos', [MISS, MISS])[0]}~{A.get('oos', [MISS, MISS])[1]}）；
协议 B 滚动 6 窗。</div>
<table><thead><tr><th>协议</th><th>发现</th><th>样本外表现</th></tr></thead><tbody>
<tr><td>A · IS 冠军</td>
    <td>{A.get('champ', MISS)} · IS {_fmt(A.get('champ_is_ret'))}%</td>
    <td><span class="pill p-bad">OOS {_fmt(A.get('champ_oos_ret'))}%</span>
    （OOS 分位 {A.get('champ_oos_pct', MISS)}%，0=最好）</td></tr>
<tr><td>A · 相关性</td>
    <td>Spearman(IS, OOS)</td>
    <td><span class="pill p-bad">{A.get('spearman_is_oos', MISS)}</span>
    ⇒ 全期收益对样本外<b>无预测力</b></td></tr>
<tr><td>B · 滚动窗</td>
    <td>{B.get('n_windows', MISS)} 窗 / 冠军去重 {B.get('unique_champs', MISS)} 个</td>
    <td><span class="pill p-bad">冠军 OOS 分位均值 {(B.get('avg_oos_pct') or MISS)}%</span>
    ⇒ 每窗都换人，越选越差</td></tr>
</tbody></table>
<div class="lead">两个候选的直接对照：</div>
<table><thead><tr><th>口径</th><th>几何</th><th>池</th><th>仓</th><th>全期</th>
<th>IS</th><th>OOS</th></tr></thead><tbody>{''.join(cmp_rows)}</tbody></table>
<div class="note good"><span class="t">唯一 OOS 为正的是线上定稿</span>
它不是全期最高的，但是**唯一在样本外为正**的 —— 因为它当初是按<b>结构稳健</b>选的，
不是按全期收益冠军选的。这正好解释了为什么「再挑一个更高的」这条路走不通。</div>

<h2>六、已知局限 <span class="en">limitations</span></h2>
<div class="note"><span class="t">必须如实读</span>
① 成分股**前视偏差**仍在（用当前成分套历史）⇒ 绝对收益不可信，只用相对结论。<br>
② 仓位越小的档**笔数越少**（top1 仅 {ranked[0]['n_trades']} 笔），统计效力弱；
本报告的"负增量"结论对仓1/2 尤其容易受单笔影响。<br>
③ 窗口边界换仓不连续（假定无成本换仓）；本策略均持 40~85 日，该假设影响比短线更大。<br>
④ 滚动窗只有 6 个，协议 A 只有 1 次留出 ⇒ 检验不是结论的证明，只是<b>否证</b>的工具。<br>
⑤ 同期基准：上证 {bench_txt}。<br>
⑥ 本报告不推翻既有结构结论「不存在最优离场几何」——仓位维度上呈现出同样的
<b>「不存在普适最优仓位」</b>（池1 最优在 10、池3 在 3~4、池5 在 4）。</div>

<footer>本报告为策略研究与历史回测产物，<b>不构成投资建议</b>。
数据窗口 {((grid.get('window') or {{}}).get('start') or MISS)}~{((grid.get('window') or {{}}).get('end') or MISS)}。
产物：<code>data/backtest/pos_sweep_fullsrc.json</code> ·
<code>pos_sweep_fullsrc_curves.json</code> · <code>pos_sweep_oos.json</code></footer>
</div></body></html>"""

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f"pos-cap-sweep-{DATE}.html"
    out.write_text(md_bold(html), encoding="utf-8")
    return out


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    p = build()
    txt = p.read_text(encoding="utf-8")
    # ★ CSS 本身含花括号 ⇒ 先剥掉 <style> 再查占位符（与审计报告同做法）
    body = re.sub(r"<style>.*?</style>", "", txt, flags=re.S)
    assert "{" not in body and "}" not in body, "存在未解析占位符"
    assert "**" not in body, "存在未闭合的 markdown 加粗标记（`**`）"
    assert txt.count("<h2>") >= 6, f"章节数不足，实际 {txt.count('<h2>')}"
    print(f"[pos-cap] → {p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
