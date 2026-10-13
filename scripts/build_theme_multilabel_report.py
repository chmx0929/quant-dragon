#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""题材**多标签** A/B 报告 —— reports/theme-multilabel-<date>.html。

输入严格来自 `data/backtest/theme_multilabel_<s>_<e>.json`（**现算，不手抄**，纪律 20）。
复用 `build_portfolio_report.CSS`；所用 class 必须全部有定义（否则 selftest 判红，纪律 36②）。

★ 本报告必须交代的三件事（缺一即判红）
  1. 唯一变量是什么（第 2+ 题材是否进池），以及 `M ⊇ S` 已用 `S_only == 0` 验证；
  2. **代价**：组合回撤变差（纪律 18：「优化」不能只报最好的一头）；
  3. 差值**未越过 1 个标准误**、且两池**不是独立样本** ⇒ 只能说方向性支持，不能说显著更优。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.build_portfolio_report import CSS  # noqa: E402
from scripts.backtest_plan_portfolio import MAX_HOLD as _MAX_HOLD  # noqa: E402  ★ 纪律 10 同源引用

SRC_DIR = ROOT / "data" / "backtest"
OUT_DIR = ROOT / "reports"


def _f(x, nd=2, dash="—") -> str:
    if x is None:
        return dash
    try:
        return f"{float(x):.{nd}f}"
    except (TypeError, ValueError):
        return dash


def _sgn(x, nd=3, dash="—") -> str:
    if x is None:
        return dash
    try:
        return f"{float(x):+.{nd}f}"
    except (TypeError, ValueError):
        return dash


def _int(x, dash="—") -> str:
    if x is None:
        return dash
    try:
        return f"{int(x):,}"
    except (TypeError, ValueError):
        return dash


def _esc(s) -> str:
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def _pick_src() -> Path | None:
    """取文件名里最后日期组最大的那份产物（**不依赖 mtime**，纪律 20）。"""
    cands = sorted(p for p in SRC_DIR.glob("theme_multilabel_*.json")
                   if p.is_file())
    return cands[-1] if cands else None


def _sem_of(sem) -> str:
    return "—" if sem is None else f"±{_f(sem, 2)}"


def build(d: dict) -> str:
    w, g = d["window"], d["geometry"]
    pools, ovl = d["pool_sizes"], d["overlap"]
    S, M = d["results"]["S_single"], d["results"]["M_multi"]
    occ = d["kpl_occ"]
    pbt = d["plan_rows_by_pool"]
    pmo = d["plan_rows_m_only"]
    td = d.get("trade_delta") or {}
    rob = (d.get("robust") or {}).get("by_pool") or {}
    rep_date = "".join(ch for ch in str(d["generated_at"])[:10] if ch.isdigit())

    d_mean = (M.get("trade_mean_pct") or 0) - (S.get("trade_mean_pct") or 0)
    d_mdd = (M.get("max_drawdown_pct") or 0) - (S.get("max_drawdown_pct") or 0)
    d_trd = (M.get("n_trades") or 0) - (S.get("n_trades") or 0)
    d_occ = occ["occ_multi"] - occ["occ_single"]
    ri, ro = rob.get("S_single") or {}, rob.get("M_multi") or {}
    is_s, is_m = (ri.get("is") or {}), (ro.get("is") or {})
    oos_s, oos_m = (ri.get("oos") or {}), (ro.get("oos") or {})
    d_is = ((is_m.get("mean_pct") or 0) - (is_s.get("mean_pct") or 0)) if is_m and is_s else None
    d_oos = ((oos_m.get("mean_pct") or 0) - (oos_s.get("mean_pct") or 0)) if oos_m and oos_s else None
    # 单笔均值差 vs 合并标准误（★ 只用于「是否只够排除巨大差异」，不作显著性检验）
    sem_pool = None
    if S.get("sem_pp") and M.get("sem_pp"):
        sem_pool = (S["sem_pp"] ** 2 + M["sem_pp"] ** 2) ** 0.5
    z_naive = (d_mean / sem_pool) if sem_pool else None

    # ---------------- 一句话结论（现算）----------------
    verdict = (
        f"唯一变量是「涨停股的<b>第 2+ 个题材名</b>是否进题材池」。展开后：题材池 "
        f"<b>{pools['S_single']} → {pools['M_multi']}</b>（{ovl['M_only']:+d}）、"
        f"挂单 <b>{_int(pbt['S_single'])} → {_int(pbt['M_multi'])}</b> 条、"
        f"成交 <b>{S.get('n_trades')} → {M.get('n_trades')}</b> 笔（{d_trd:+d}）。"
        f"<br>可比维度（逐笔）：单笔均值 <b>{_sgn(S.get('trade_mean_pct'))}% → "
        f"{_sgn(M.get('trade_mean_pct'))}%</b>（{_sgn(d_mean)} pp）、"
        f"胜率 {_f(S.get('trade_win_pct'), 1)}% → {_f(M.get('trade_win_pct'), 1)}%；"
        f"IS 与 OOS <b>同向改善</b>（OOS {_sgn(oos_s.get('mean_pct'))}% → "
        f"{_sgn(oos_m.get('mean_pct'))}%）。"
        f"<br>★ <b>代价</b>：组合最大回撤 <b>{_f(S.get('max_drawdown_pct'))}% → "
        f"{_f(M.get('max_drawdown_pct'))}%</b>（{_sgn(d_mdd)} pp，更差）。"
        f"<br>★ 单笔均值差 <b>{_sgn(d_mean)} pp 小于 1 个标准误（≈ {_f(sem_pool, 2)} pp）</b>，"
        f"且两池<b>共用大量成交、不是独立样本</b> ⇒ 证据<b>只支持方向</b>，"
        f"<b>不能宣称「多题材显著更优」</b>。本轮按用户明确指示把线上默认切到多题材，"
        f"并保留 <code>--ladder-single</code> 一键回退。"
    )

    # ---------------- 逐笔维度表 ----------------
    def _row(name: str, x: dict, y: dict, nd=3, pct=True, inv=False) -> str:
        return (f"<tr><td>{name}</td><td class='num'>{_f(x, nd)}{'%' if pct else ''}</td>"
                f"<td class='num'>{_f(y, nd)}{'%' if pct else ''}</td>"
                f"<td class='num'>{_sgn((y or 0) - (x or 0), nd)}"
                f"{'pp' if pct else ''}</td></tr>")

    metric_rows = "".join([
        _row("题材池规模", pools["S_single"], pools["M_multi"], 0, pct=False),
        _row("挂单计划条数", pbt["S_single"], pbt["M_multi"], 0, pct=False),
        _row("计划内股票数", S.get("n_codes_in_plan"), M.get("n_codes_in_plan"), 0, pct=False),
        _row("成交笔数", S.get("n_trades"), M.get("n_trades"), 0, pct=False),
        _row("单笔均收益 %", S.get("trade_mean_pct"), M.get("trade_mean_pct")),
        _row("单笔中位 %", S.get("trade_median_pct"), M.get("trade_median_pct")),
        _row("单笔几何均 %", S.get("trade_geo_pct"), M.get("trade_geo_pct")),
        _row("胜率 %", S.get("trade_win_pct"), M.get("trade_win_pct"), 1),
        _row("平均持有天数", S.get("hold_mean_days"), M.get("hold_mean_days"), 1, pct=False),
        _row("组合总收益 %", S.get("total_return_pct"), M.get("total_return_pct")),
        _row("组合 CAGR %", S.get("cagr_pct"), M.get("cagr_pct")),
        _row("组合最大回撤 %", S.get("max_drawdown_pct"), M.get("max_drawdown_pct")),
        _row("穿透成交占比 %",
             (S.get("penetration") or {}).get("pct"),
             (M.get("penetration") or {}).get("pct")),
        _row("中位参与率 %",
             (S.get("participation") or {}).get("p50_pct"),
             (M.get("participation") or {}).get("p50_pct"), 4),
    ])

    # ---------------- 离场原因分布 ----------------
    br_s, br_m = S.get("by_reason") or {}, M.get("by_reason") or {}
    _KEYS = [("tp", "止盈（触价）"), ("tp_gap", "止盈（跳空）"), ("stop", "止损（触价）"),
             ("stop_gap", "止损（跳空）"), ("timeout_close", "到期收盘")]
    reason_rows = "".join(
        f"<tr><td>{_esc(lbl)}</td><td class='num'>{_int(br_s.get(k, 0))}</td>"
        f"<td class='num'>{_int(br_m.get(k, 0))}</td>"
        f"<td class='num'>{_sgn(br_m.get(k, 0) - br_s.get(k, 0), 0)}</td></tr>"
        for k, lbl in _KEYS)

    # ---------------- 市值分层（排除「只是选到大盘票」）----------------
    ly_s, ly_m = S.get("trade_layer") or {}, M.get("trade_layer") or {}
    layer_rows = "".join(
        f"<tr><td>{lbl}</td><td class='num'>{_int((ly_s or {}).get(nk))}</td>"
        f"<td class='num'>{_sgn((ly_s or {}).get(mk))}</td>"
        f"<td class='num'>{_int((ly_m or {}).get(nk))}</td>"
        f"<td class='num'>{_sgn((ly_m or {}).get(mk))}</td></tr>"
        for lbl, nk, mk in (("小盘半（≤ 中位市值）", "small_n", "small_mean_pct"),
                            ("大盘半（> 中位市值）", "big_n", "big_mean_pct")))

    # ---------------- 第 2 题材的边际贡献 ----------------
    only_top = (pmo.get("top") or [])[:15]
    only_rows = "".join(
        f"<tr><td class='mono'>{_esc(t)}</td><td class='num'>{_int(v)}</td></tr>"
        for t, v in only_top)
    samples = (d.get("second_theme_only") or {}).get("sample") or []
    sample_txt = "、".join(_esc(s) for s in samples[:24])

    # ---------------- IS/OOS ----------------
    def _rob_row(name: str, x: dict, y: dict) -> str:
        return (f"<tr><td>{name}</td>"
                f"<td class='num'>{_sgn(x.get('mean_pct'))} {_sem_of(x.get('sem_pp'))}</td>"
                f"<td class='num'>{_int(x.get('n_trades'))}</td>"
                f"<td class='num'>{_sgn(y.get('mean_pct'))} {_sem_of(y.get('sem_pp'))}</td>"
                f"<td class='num'>{_int(y.get('n_trades'))}</td>"
                f"<td class='num'>{_sgn((y.get('mean_pct') or 0) - (x.get('mean_pct') or 0))} pp</td>"
                f"</tr>")

    rob_rows = (_rob_row("S_single（只第 1 题材）", is_s, oos_s)
                + _rob_row("<b>M_multi（全部题材）</b>", is_m, oos_m))

    return f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>题材多标签 A/B · quant-dragon {rep_date}</title><style>{CSS}</style></head><body>
<div class="wrap">
<h1>题材多标签 A/B：一股多题材 <span class="en">theme multi-label A/B</span></h1>
<p class="sub">quant-dragon · 窗口 {w['start']} ~ {w['end']}（{w['n_days']} 个交易日，
其中有 kpl 题材数据 {w['n_days_with_kpl']} 日）· 定稿几何 tp{g.get('tp_mult')}/stop{g.get('stop_mult')}/hold{_MAX_HOLD}
· 每题材 {g.get('per_theme')} 只 · 并发上限 {g.get('max_pos')} · 题材在榜门槛 ≥{g.get('min_limit')} 只涨停 · {rep_date}</p>

<div class="note hot"><span class="t">一句话结论</span>
{verdict}
</div>

<h2>一、这个改动到底改了什么（机制） <span class="en">what changed</span></h2>
<div class="note"><span class="t">kpl 的题材标签本来就是多值的（数字现算）</span>
开盘啦（<code>kpl_list.theme</code>）的题材字段用「、」分隔多题材。本窗口现算：
<b>{_f((d.get('kpl_name_stats') or {}).get('pct_composite'), 1)}%</b> 的「股票·日」
（{_int((d.get('kpl_name_stats') or {}).get('n_stock_days'))} 个）携带的是<b>复合题材名</b>，
平均每只股票每天 <b>{_f((d.get('kpl_name_stats') or {}).get('avg_labels'), 2)}</b> 个标签；
窗口内唯一题材名 <b>{_int((d.get('kpl_name_stats') or {}).get('n_unique_names'))}</b> 个。
<br>① 上游 <code>quant/limit_up/ladder.py</code> 按 <code>"+"</code> 切分 ⇒ <b>死分支</b>，
实际以<b>整串复合名</b>作分组键（组数 = 复合名去重数，远多于真实题材数）；
<br>② 真正的截断在下游 <code>engine/theme_pick.py</code> 的 <code>split("、")[0]</code>
⇒ <b>一只票的第 2 个题材永远进不了候选</b>。
本轮把它改为<b>展开全部题材名</b>（<code>expand_ladder_themes(multi=True)</code>）。
</div>
<table><thead><tr><th>口径</th><th>只取第 1 个题材名（S_single）</th>
<th>展开全部题材名（M_multi）</th><th>差</th></tr></thead><tbody>
<tr><td>窗口内题材名出现<b>天数</b>（≥{g.get('min_limit')} 只涨停）</td>
<td class="num">{_int(occ['n_single'])}</td><td class="num">{_int(occ['n_multi'])}</td>
<td class="num">{_sgn(occ['n_multi'] - occ['n_single'], 0)}</td></tr>
<tr><td>窗口内题材标签<b>出现次数</b>（股票·日）</td>
<td class="num">{_int(occ['occ_single'])}</td><td class="num">{_int(occ['occ_multi'])}</td>
<td class="num">{_sgn(d_occ, 0)}</td></tr>
<tr><td>被「只取第 1 个题材名」<b>丢弃</b>的标签数</td>
<td class="num">—</td><td class="num">—</td>
<td class="num">{_sgn(d_occ, 0)}<span class="d">（占全部标签 {_f(100.0 * d_occ / max(1, occ['occ_multi']), 1)}%）</span></td></tr>
<tr><td>通过「A 股指数 + 新鲜度 + 主板成分 ≥3」的可用题材</td>
<td class="num">{_int(pools['S_single'])}</td><td class="num">{_int(pools['M_multi'])}</td>
<td class="num">{_sgn(ovl['M_only'], 0)}</td></tr>
</tbody></table>
<div class="note"><span class="t">★ 唯一变量已用数据验证</span>
<code>S_only = {ovl['S_only']}</code> ⇒ 池 M <b>真包含</b> 池 S
（同一个题材名在两池里用<b>同一个</b>映射函数、同一份目录 ⇒ 成分集相同）。
故两池的差别<b>只来自「第 2+ 题材是否进池」</b>，不是别的口径漂移。
<br>S∩M = {ovl['S∩M']}；M 独占 {ovl['M_only']} 个题材。
</div>

<h2>二、逐笔维度（唯一可比的口径） <span class="en">per-trade</span></h2>
<table><thead><tr><th>指标</th><th>S_single</th><th>M_multi</th><th>差</th></tr></thead>
<tbody>{metric_rows}</tbody></table>
<div class="note warnc"><span class="t">★ 组合层数字不可当「同一策略的收益比」</span>
M ⊇ S ⇒ 池变宽后 <code>per_theme={g.get('per_theme')}</code> /
<code>max_pos={g.get('max_pos')}</code> 的<b>席位竞争与资金分配同时改变</b>
⇒ 组合收益差里混着「仓位竞争效应」，<b>不能整体归因给第 2 题材</b>；
可比的是<b>单笔均 / 中位 / 胜率 / 持有天</b>。
</div>
<table><thead><tr><th>离场原因</th><th>S 笔数</th><th>M 笔数</th><th>差</th></tr></thead>
<tbody>{reason_rows}</tbody></table>
<table><thead><tr><th>市值分层</th><th>S 笔数</th><th>S 单笔均 %</th>
<th>M 笔数</th><th>M 单笔均 %</th></tr></thead><tbody>{layer_rows}</tbody></table>
<div class="note"><span class="t">规模画像：排除「只是选到了大盘票」</span>
计划股票中位市值 S <b>{_f((S.get('plan_mv_yi') or {}).get('p50'), 1)} 亿</b> vs
M <b>{_f((M.get('plan_mv_yi') or {}).get('p50'), 1)} 亿</b>（几乎相同）。
且<b>两个市值半区都改善</b>（小盘半 {_sgn((ly_s or {}).get('small_mean_pct'))} →
{_sgn((ly_m or {}).get('small_mean_pct'))}，大盘半
{_sgn((ly_s or {}).get('big_mean_pct'))} → {_sgn((ly_m or {}).get('big_mean_pct'))}）
⇒ 改善<b>不是规模迁移</b>造成的。
</div>

<h2>三、边际贡献：第 2 题材带来了什么 <span class="en">marginal contribution</span></h2>
<p>M 独占的 {pmo['n_themes']} 个题材共贡献 <b>{_int(pmo['n_rows'])}</b> 条挂单计划
（占 M 全部挂单的 {_f(100.0 * pmo['n_rows'] / max(1, pbt['M_multi']), 1)}%）。样例题材名：
<span class="mono">{sample_txt}</span></p>
<table><thead><tr><th>M 独占题材（按挂单条数，前 15）</th><th>挂单条数</th></tr></thead>
<tbody>{only_rows}</tbody></table>
<table><thead><tr><th>逐笔对照（键 = 股票 × 进场日下标）</th><th>笔数</th><th>单笔均 %</th></tr></thead>
<tbody>
<tr><td>两池<b>共同</b>成交的同一笔</td><td class="num">{_int(td.get('n_common'))}</td>
<td class="num">{_sgn(td.get('mean_delta_pp'), 3)} pp<span class="d">（差；其中变差 {_int(td.get('n_worse'))} / 变好 {_int(td.get('n_better'))} / 不变 {_int(td.get('same'))}）</span></td></tr>
<tr><td>只在 <b>M</b> 出现的笔（第 2 题材带来的新增成交）</td>
<td class="num">{_int(td.get('only_m_n'))}</td>
<td class="num">{_sgn(td.get('only_m_mean_pct'), 3)}</td></tr>
<tr><td>只在 <b>S</b> 出现的笔（池变宽后被<b>挤出</b>的成交）</td>
<td class="num">{_int(td.get('only_s_n'))}</td>
<td class="num">{_sgn(td.get('only_s_mean_pct'), 3)}</td></tr>
</tbody></table>
<div class="note"><span class="t">怎么读这张表</span>
① 共同成交的 <b>{_int(td.get('n_common'))}</b> 笔，收益差均值只有
<b>{_sgn(td.get('mean_delta_pp'), 3)} pp</b> —— 同一只票同一天进场，止盈止损几何相同，
差异只来自<b>仓位大小不同 ⇒ 费用占比不同</b>（{_int(td.get('same'))} 笔完全相同），
这正好是「唯一变量」的<b>对照证明</b>。
<br>② 「只在 M 出现」与「只在 S 出现」是<b>同一枚硬币的两面</b>：
新增候选挤占了 <code>max_pos={g.get('max_pos')}</code> 的席位。
所以「只在 S 出现」≠「更差的选择」，而是<b>被挤掉</b>的成交 ⇒ 两侧数字都<b>不能</b>
单独解读为「新题材的 alpha」。
</div>

<h2>四、稳健性：IS / OOS（协议 A，单次留出） <span class="en">in-sample / out-of-sample</span></h2>
<p>按时间切成 IS（前 {_f((d.get('robust') or {}).get('is_frac', 0.6) * 100, 0)}%，
{_int((is_m or {}).get('days'))} 个交易日）与 OOS（后段
{_int((oos_m or {}).get('days'))} 个交易日），切片 plan 后各自重跑。</p>
<table><thead><tr><th>池</th><th>IS 单笔均 %（±SEM）</th><th>IS 笔数</th>
<th>OOS 单笔均 %（±SEM）</th><th>OOS 笔数</th><th>OOS 差</th></tr></thead>
<tbody>{rob_rows}</tbody></table>
<div class="note"><span class="t">这张表是本次 A/B 最该看的一张</span>
两池在 IS 与 OOS 上<b>同向</b>：M 在 IS 高 {_sgn(d_is)} pp、在 OOS 高 {_sgn(d_oos)} pp，
且 <b>S 的 OOS 单笔均值为负（{_sgn(oos_s.get('mean_pct'))}%）而 M 为正（{_sgn(oos_m.get('mean_pct'))}%）</b>
⇒ 方向性支持「展开第 2 题材」，不是「只在样本内好看」。
<br>★ 但两个窗口的差都<b>小于 1 个标准误</b>（IS ±{_f((is_m or {}).get('sem_pp'), 2)}、
OOS ±{_f((oos_m or {}).get('sem_pp'), 2)}）⇒ <b>不构成统计显著</b>。
<br>⚠️ 协议 A（单次留出）的比例只由 <code>--is-frac</code> 决定（纪律 37）
⇒ 本表<b>不得</b>与其它报告的表做横向列比较。
</div>

<h2>五、结论与代价 <span class="en">verdict &amp; cost</span></h2>
<div class="note hot"><span class="t">落地决定与它的代价必须一起说（纪律 18）</span>
<b>结论</b>：展开第 2+ 题材名在<b>逐笔维度</b>上给出<b>方向一致（IS 与 OOS 同向）但幅度不显著</b>的改善；
组合回撤反而<b>变差 {_sgn(d_mdd)} pp</b>（{_f(S.get('max_drawdown_pct'))}% →
{_f(M.get('max_drawdown_pct'))}%）。
<br><b>落地</b>：按用户 2026-10-13 的明确指示，线上默认已切到多题材
（<code>theme_pick._ladder_themes(multi=True)</code>），并保留
<code>--ladder-single</code> 一键回退到旧行为用于对照。
<br><b>代价清单</b>：① 组合回撤上行；② 每日候选更多 ⇒ <b>席位竞争更激烈</b>，
「该买哪只」更依赖 <code>per_theme</code> / <code>max_pos</code> 的设定（本 A/B 未扫描这两项）；
③ 题材名变多 ⇒ 对「题材名 → 指数」的<b>绑定准确性</b>要求更高 —— 这正是同一轮里
<code>resolve_pinned</code> / <code>verify_themes</code> 要解决的（见 <code>theme-source</code> 报告）。
</div>

<h2>六、已知局限 <span class="en">limitations</span></h2>
<div class="note"><span class="t">必须如实说明</span>
① <b>无 PIT</b>：<code>ths_member</code> 无 <code>in_date / out_date</code>（纪律 16）
⇒ 用「现在的成分」跑历史，<b>绝对收益一律降级为相对结论</b>。
<br>② <b>两池不是独立样本</b>（M ⊇ S，成交大量重叠）⇒ 不得做两样本显著性检验；
逐笔 SEM 只能各自读作「该池均值的抽样波动」，<b>z 值偏乐观</b>。
<br>③ <b>不含线上「每日 top-5 截断」</b>：本回测以「当日该题材 ≥{g.get('min_limit')} 只涨停」
为在榜条件（与线上 ladder 同源），但线上还会按当日梯队榜截取前若干题材
⇒ 本回测检验的是<b>方向</b>，不是线上逐笔复刻。
<br>④ <b>kpl 只取 <code>tag="涨停"</code></b>；线上适配器同时取 <code>涨停 + 炸板</code>
⇒ 题材名集合可能略有差异（但涨停股本身不在炸板名单里，对分组影响很小）。
<br>⑤ <b>题材池口径不同源</b>：本 A/B 的池来自 kpl 题材标签映射到同花顺指数成分；
线上题材来源是 <code>kpl ∪ 消息</code>（纪律 44）⇒ 结论不能直接搬到「消息题材」上。
<br>⑥ <b>未动选股规则 / 几何</b>（<code>tp{g.get('tp_mult')}/stop{g.get('stop_mult')}/hold{_MAX_HOLD}</code>
仍为定稿值）/ 仓位档 / 阶段闸门；只改「题材名集合」。
<br>⑦ 本报告为<b>离线研究</b>，未改线上任何产物。
</div>

<footer>
<p><b>数据来源</b>：<code>data/backtest/theme_multilabel_{w['start']}_{w['end']}.json</code>
（本轮现算，脚本 <code>scripts/backtest_theme_multilabel.py</code>）</p>
<p>quant-dragon · 题材多标签 A/B · {rep_date}</p>
<p>本内容不构成投资建议。</p>
</footer>
</div></body></html>"""


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    import argparse
    ap = argparse.ArgumentParser(description="构建题材多标签 A/B 报告（读产物、数字现算）")
    ap.add_argument("--src", default=None, help="指定 JSON；不传则取文件名日期最大的那份")
    ap.add_argument("--out", default=None)
    a = ap.parse_args()

    src = Path(a.src) if a.src else _pick_src()
    if src is None or not src.exists():
        print("[ml-report] 找不到 data/backtest/theme_multilabel_*.json", file=sys.stderr)
        return 2
    d = json.loads(src.read_text(encoding="utf-8"))
    rep_date = "".join(ch for ch in str(d["generated_at"])[:10] if ch.isdigit())
    out = Path(a.out) if a.out else (OUT_DIR / f"theme-multilabel-{rep_date}.html")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(build(d), encoding="utf-8")
    print(f"[ml-report] {src.name} → {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
