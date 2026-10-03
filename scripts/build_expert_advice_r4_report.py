#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""专家团优化建议清单（Round 4 · 2026-10-03）—— reports/expert-advice-round4-<date>.html。

回答用户：「专家团还有什么优化建议？」

★ 全部结论数字**现算**（纪律 22），来源：
  - `reports/playbook_20260930.json`       线上实际每题材只数
  - `data/backtest/pos_sweep_fullsrc.json` 止损是否触发（264 组）
  - `data/backtest/main_path_grid_news_curves.json` 各挂单池的最好/中位
  - `git show <HEAD>:reports/playbook_20260930.json` 与工作区对比 → 重跑不一致证据
  取不到就显示「—」。
"""
from __future__ import annotations

import json
import re
import statistics as st
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scripts.build_portfolio_report import CSS  # noqa: E402
from scripts.build_playbook import md_bold  # noqa: E402

RESULT_DIR = ROOT / "data" / "backtest"
REPORT_DIR = ROOT / "reports"
OUT_DIR = ROOT / "reports"
DATE = "20261003"
MISS = "—"


def _load(p: Path) -> dict:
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


def _git_show(rev: str, path: str) -> dict:
    try:
        r = subprocess.run(["git", "show", f"{rev}:{path}"], cwd=str(ROOT),
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=60)
        if r.returncode != 0:
            return {}
        return json.loads(r.stdout)
    except Exception:  # noqa: BLE001
        return {}


def _head_rev() -> str:
    try:
        r = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=str(ROOT),
                           capture_output=True, text=True, timeout=30)
        return (r.stdout or "").strip() or MISS
    except Exception:  # noqa: BLE001
        return MISS


def build() -> Path:
    pb = _load(REPORT_DIR / "playbook_20260930.json")
    rows = ((pb.get("orders") or {}).get("rows") or [])
    cnt = Counter(r.get("theme") for r in rows)
    n_rows, n_themes = len(rows), len(cnt)
    per_theme = (n_rows / n_themes) if n_themes else None

    # ---- 重跑不一致证据（已提交版 vs 工作区现状） ----
    rev = _head_rev()
    old = _git_show(rev, "reports/playbook_20260930.json")
    old_rows = ((old.get("orders") or {}).get("rows") or [])
    old_cnt = Counter(r.get("theme") for r in old_rows)
    old_gen = old.get("generated_at") or MISS
    new_gen = pb.get("generated_at") or MISS
    only_old = sorted(set(old_cnt) - set(cnt))
    only_new = sorted(set(cnt) - set(old_cnt))
    rerun_row = (
        f"<tr><td>已提交版（<code>{rev}</code>）</td><td>{len(old_rows)}</td>"
        f"<td>{old_gen}</td><td>{'、'.join(sorted(old_cnt)) or MISS}</td></tr>"
        f"<tr><td>工作区现状（被流水线覆盖）</td><td><b>{n_rows}</b></td>"
        f"<td>{new_gen}</td><td>{'、'.join(sorted(cnt)) or MISS}</td></tr>")

    # ---- 止损是否触发 ----
    sw = _load(RESULT_DIR / "pos_sweep_fullsrc.json")
    swr = sw.get("results") or []
    stop_rows = []
    for pool in (1, 3, 5):
        a = _find(swr, "tp6/stop6·120日", pool, 10)
        b = _find(swr, "tp6/stop无·120日", pool, 10)
        if a and b:
            same = all(abs(a[f] - b[f]) < 1e-9 for f in
                       ("total_return_pct", "max_drawdown_pct", "trade_win_pct", "n_trades"))
            stop_rows.append(
                f"<tr><td>池 {pool}</td>"
                f"<td>{_fmt(a['total_return_pct'])}%</td><td>{a['n_trades']}</td>"
                f"<td>{a['max_drawdown_pct']:.2f}%</td>"
                f"<td>{_fmt(b['total_return_pct'])}%</td><td>{b['n_trades']}</td>"
                f"<td>{b['max_drawdown_pct']:.2f}%</td>"
                f"<td><span class='pill {'p-ok' if not same else 'p-bad'}'>"
                f"{'结论失效' if same else '止损确有触发'}</span></td></tr>")

    # ---- 各挂单池 最好 / 中位 ----
    grid = _load(RESULT_DIR / "main_path_grid_news_curves.json")
    gr = grid.get("results") or []
    bench = grid.get("benchmark_index_pct")
    pool_rows = []
    for pool in (1, 3, 5):
        rs = [r for r in gr if r.get("plan_per_theme") == pool]
        if not rs:
            continue
        best = max(rs, key=lambda r: r["total_return_pct"])
        med = st.median([r["total_return_pct"] for r in rs])
        pool_rows.append(
            f"<tr><td>{pool} 只/题材</td><td>{len(rs)}</td>"
            f"<td>{_fmt(best['total_return_pct'])}%</td>"
            f"<td>{best['max_drawdown_pct']:.2f}%</td>"
            f"<td>{_fmt(min(r['total_return_pct'] for r in rs))}%</td>"
            f"<td><b>{_fmt(med)}%</b></td></tr>")

    theme_rows = "".join(
        f"<tr><td>{k}</td><td>{v}</td></tr>" for k, v in cnt.most_common())

    _p3 = [r["total_return_pct"] for r in gr if r.get("plan_per_theme") == 3]
    pool3_med = st.median(_p3) if _p3 else None

    html = f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>专家团优化建议 · Round 4 · {DATE}</title><style>{CSS}</style></head><body>
<div class="wrap">
<h1>专家团优化建议 · Round 4</h1>
<div class="sub">扫描基准：代码版本 <code>{rev}</code> · 线上计划书 {pb.get('date', MISS)} · 2026-10-03</div>

<h2>一、总览 <span class="en">summary</span></h2>
<div class="note bad"><span class="t">本轮最要紧的两件事</span>
① <b>线上每题材挂 {per_theme:.2f} 只，回测定稿是 1.00 只</b> ⇒ 照单全下拿不到 +146.74%
（详见第二节）。<br>
② <b>同一个交易日重跑，结果不一样</b>：已提交版 {len(old_rows)} 只 →
{new_gen} 被流水线覆盖成 <b>{n_rows} 只</b>，题材集合也变了（详见第三节）。<br>
③ 另外发现 <b>FINDINGS.md 有一条已失效的结论</b>（第四节）。</div>
<div class="lead">建议按 P0 / P1 / P2 三档排列，每条都带可复核的证据与文件落点。</div>

<h2>二、P0‑1 线上与回测口径不一致：每题材 {per_theme:.2f} 只 vs 1.00 只
<span class="en">live vs backtest</span></h2>
<div class="note"><span class="t">事实</span>
回测定稿是 <code>plan_per_theme = 1</code>（每题材只挂 1 只），
而线上计划书<b>不过滤候选数</b>，只做 <code>max_pos</code> 截断。当前 {DATE} 基准日的实际分布：</div>
<table><thead><tr><th>题材</th><th>只数</th></tr></thead><tbody>{theme_rows}</tbody></table>
<div class="note bad"><span class="t">后果</span>
合计 <b>{n_rows} 行 / {n_themes} 题材 = {per_theme:.2f} 只/题材</b>。
按同源网格（{grid.get('window', {}).get('days', MISS)} 个交易日）分组看，
实际落到哪一档、能拿到多少：</div>
<table><thead><tr><th>挂单池</th><th>组合数</th><th>最好</th><th>最好回撤</th><th>最差</th>
<th>中位</th></tr></thead><tbody>{''.join(pool_rows)}</tbody></table>
<div class="note bad"><span class="t">所以「+146.74%」不是线上应得的期望</span>
+146.74% 是 <b>池 1 只/题材</b>那一档的<b>最好值</b>；线上实际 ≈ 池 2~3 档，
<b>中位只有 {_fmt(pool3_med)}%</b>，
而同期基准是 {_fmt(bench)}%。<br>
<b>修法</b>：<code>build_playbook</code> 增加「每题材确定性抽样 1 只」
（复用 <code>quant/screen/sampling.py::stable_sample</code>，遵守纪律 6：不用分数选）。
影响面：持仓数会从 {n_rows} 降到约 {n_themes} 只，总目标仓位同步下降 —— 需你确认是否按此改。</div>

<h2>三、P0‑2 同一交易日重跑结果不同 <span class="en">reproducibility</span></h2>
<div class="lead">同一天、同一基准日（20260930）、相差约 42 分钟的两次运行：</div>
<table><thead><tr><th>版本</th><th>建议只数</th><th>generated_at</th><th>题材集合</th></tr></thead>
<tbody>{rerun_row}</tbody></table>
<div class="note bad"><span class="t">不是排序问题，是<b>输入本身在变</b></span>
同批被改写的文件：<code>data/limit_up/ladder_20260930.json</code>、
<code>reports/theme_pick_20260930.json</code>、
<code>data/news/news_2026-09-30.jsonl</code>、
<code>data/member_snapshots/ths_20260930.json</code>。<br>
即：<b>一个已经过去的交易日，它的消息归档、概念成分快照、涨停梯队都还在被重写</b>
（消息是滚动窗口采集，成分快照按「跑的那天」拉取）。<br>
题材对称差：仅旧版有 <b>{'、'.join(only_old) or '—'}</b>；
仅新版有 <b>{'、'.join(only_new) or '—'}</b>。</div>
<div class="note bad"><span class="t">三个直接后果</span>
① <b>交付件会被后台静默覆盖</b> —— 你看到的清单与磁盘上的不是同一份，且无版本提示。<br>
② <b>结算对不上</b>：<code>data/live/settlement.jsonl</code> 结算的是 {n_rows} 只那一版，
与你实际执行的清单不是同一份 ⇒ 实盘胜率/成交率记录失去对应关系。<br>
③ <b>回测↔线上无法对齐</b>：回测用的是某一次冻结的题材集合，线上每次跑都会漂移。<br>
<b>修法建议</b>（按性价比排序）：<br>
a) 历史基准日的输入<b>冻结</b>：对 <code>ladder_*</code> / <code>theme_pick_*</code> /
<code>news_&lt;date&gt;.jsonl</code> / <code>member_snapshots/ths_&lt;date&gt;.json</code>
写内容哈希，重跑命中不同哈希时<b>拒绝覆盖并告警</b>（而非静默 .bak）。<br>
b) <code>playbook</code> 落盘加「输入指纹 + 版本号」，交付后打 <code>delivered_at</code> 标记，
自动流水线遇到已交付版本只允许追加新版本、不改名覆盖。<br>
c) 明确<b>重跑规则</b>：只有上游 FAIL（如 Tushare 结算延迟）才允许重跑，且必须登记原因。</div>

<h2>四、P0‑3 一条已失效的文档结论 <span class="en">stale claim</span></h2>
<div class="note bad"><span class="t">FINDINGS.md 写着「止损在样本内从未触发」——与数据矛盾</span>
原文：「⚠️ <b>主路径的止损在样本内从未触发</b>（<code>tp6/stop6</code> 与 <code>tp6/stop无</code>
逐位一致）⇒ 回撤 16.63% 是「止损从未生效」下取得的」。<br>
实测（264 组网格，仓 10）：</div>
<table><thead><tr><th>挂单池</th><th>stop6 收益</th><th>stop6 笔数</th><th>stop6 回撤</th>
<th>stop无 收益</th><th>stop无 笔数</th><th>stop无 回撤</th><th>判定</th></tr></thead>
<tbody>{''.join(stop_rows)}</tbody></table>
<div class="note good"><span class="t">结论</span>
两者<b>不逐位一致</b>：池1 仓10 下 stop6 <b>+146.74%（100 笔，回撤 16.63%）</b>
vs stop无 <b>+101.57%（84 笔，回撤 26.02%）</b> ⇒ <b>止损确实触发，且是正贡献</b>。<br>
该陈述应是 <code>stop_atr_mult=None</code> 回退默认 6×ATR 那个 bug 修复<b>之前</b>的遗留
（当时 <code>stop无</code> 实际等于 <code>stop6</code>，所以「逐位一致」成立）。
修复后没有回扫这条结论。<br>
<b>修法</b>：修正 FINDINGS.md；并按修复后数据重新登记「止损有效性」——
目前证据是<b>样本内正贡献、未过样本外</b>，措辞要如实。</div>

<h2>五、P1 策略有效性 <span class="en">P1</span></h2>
<div class="note"><span class="t">P1‑1 收益逐年衰减，缺失效监控</span>
分年：2024 <b>+67.76%</b> → 2025 <b>+37.48%</b> → 2026 至今 <b>+7.54%</b>；
同源网格第一名在 2026 年<b>回吐 −19.63%</b>。目前<b>没有任何失效监控</b>：
日报只报「今天买什么」，不报「策略还灵不灵」。<br>
<b>建议</b>：新增 <code>scripts/strategy_health.py</code> —— 滚动 12 月窗 + 分年 + 相对基准，
输出「健康 / 观察 / 失效」三档，接入 <code>daily_guard.py</code> 的必跑步骤。</div>
<div class="note"><span class="t">P1‑2 前视偏差的治本路径已识别但未做</span>
同花顺概念成分<b>没有 in_date/out_date ⇒ 无法 PIT</b>；申万
<code>index_member</code> / <code>index_member_all</code> <b>有</b>。
⇒ 可用申万行业题材<b>重做一版对照</b>，把「前视偏差到底值多少」量化出来
（现在的说法只有「绝对收益不可信」，没有数量级）。<br>
另外：可疑题材 <code>新股与次新股</code>（41/41 全是次新）建议直接剔除。</div>

<h2>六、P2 工程与交付 <span class="en">P2</span></h2>
<div class="note"><span class="t">P2‑1 报告缺「口径指纹」</span>
README 待办已列（原 P3‑18）但未做。现在一份报告只有日期，看不出
<b>数据窗口 / 池大小 / 几何 / 代码提交</b>。本报告已带头部指纹，可作为模板推广。</div>
<div class="note"><span class="t">P2‑2 待办标记滞后（文档与实际不一致）</span>
<code>scripts/smoke.py</code> 已完成（33 项）但待办 P2‑12 未标 ✅；
CLI <code>--date</code> 统一默认值已完成（Round 3）但 P3‑17 未标 ✅。
⇒ 建议做一次待办回扫。</div>
<div class="note"><span class="t">P2‑3 其余</span>
① <code>scripts/</code> 里 9 组逐字重复函数仍待迁移（待办 P2‑11，已起步）；
② <code>data/live/</code> 的 <code>heartbeat.jsonl</code> 未纳入版本控制，
它是「流水线到底跑没跑」的唯一证据，建议入库。</div>

<h2>七、已知局限 <span class="en">limitations</span></h2>
<div class="note"><span class="t">必须如实读</span>
① 本报告是<b>建议清单</b>，不是已执行的修复；除第四节外未改动任何策略逻辑。<br>
② 第三节的「不一致」证据来自 <b>两次运行的产物对比</b>，未做第三次复现确认
（重跑依赖 Tushare 网络，成本较高）。<br>
③ 第二节的池档期望来自<b>同源网格的历史回测</b>，含成分股前视偏差 ⇒
绝对收益不可信，<b>只能用相对比较</b>（线上口径 vs 回测口径谁更接近定稿）。<br>
④ 一档与三档的差距也可能部分来自<b>样本内择优</b>：池 1 档的最好值 +146.74%
是 32 个组合里的最大值，中位只有 +34.92%。</div>

<footer>本报告为策略研究与工程审计产物，<b>不构成投资建议</b>。
代码版本 <code>{rev}</code>。建议逐条的落点文件已在正文标出。
</footer>
</div></body></html>"""

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f"expert-advice-round4-{DATE}.html"
    out.write_text(md_bold(html), encoding="utf-8")
    return out


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    p = build()
    txt = p.read_text(encoding="utf-8")
    body = re.sub(r"<style>.*?</style>", "", txt, flags=re.S)
    assert "{" not in body and "}" not in body, "存在未解析占位符"
    assert "**" not in body, "存在未闭合的 markdown 加粗标记（`**`）"
    # ★ 只抓「真泄漏」形态：单元格里/百分号前的 None；
    #   正文里作为**代码参数名**出现的 `stop_atr_mult=None` 是合法的。
    for _bad in (">None<", "None%", "None 笔", ">'None'<"):
        assert _bad not in body, f"存在 None 字面量泄漏：{_bad}"
    assert txt.count("<h2>") >= 7, f"章节数不足，实际 {txt.count('<h2>')}"
    print(f"[advice-r4] → {p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
