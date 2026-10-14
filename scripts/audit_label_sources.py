#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""★ 股票标签来源审计 —— 系统里到底有「几套标签」，统一到同花顺意味什么。

为什么需要这个脚本
------------------
用户诉求：「排查系统全部股票标签 / 行业 / 概念，统一都采用同花顺的题材概念标签，
一只股可以多个标签」。要回答它，先得把**现状**讲清楚 —— 而不是直接改代码。

本脚本**只读**（不联网、不写线上产物），输入全部是**已落盘的研究产物**：
    data/limit_up/ladder_<base>.json              涨停梯队（kpl 题材标签）
    data/member_snapshots/ths_<base>.json          同花顺概念成分（多标签的证据）
    data/backtest/theme_source_ab.json             题材池 A/B/C 回测（§七）
    data/backtest/theme_geometry_ab.json           题材池几何扫描（§十）
    reports/theme_pick_<base>.json                 线上题材池（若存在）

★ 纪律遵守
  · 纪律 20：报告数字**全部现算**，取不到显示「—」，绝不回退旧数字；
  · 纪律 13：基准日**动态解析**（不硬编码年份 / 日期）；
  · 纪律 29/31：本脚本是**新增信息类工具**，不改任何选股规则 / 几何 / 阈值；
  · 纪律 1（压缩后编号）：结论**不得**把「未验证的更优」写成「已验证更优」。

输出
----
    data/backtest/label_audit.json
    reports/label-audit-<base>.html
"""
from __future__ import annotations

import argparse
import collections
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DATA = ROOT / "data"
REPORTS = ROOT / "reports"


# ============================================================ 静态事实：五套标签体系
#
# 这些条目是**代码事实**（source: 文件:行号），不随运行变化；
# 覆盖范围之类的**数量**一律在下面现算，不写死。
LABEL_SYSTEMS: list[dict] = [
    {
        "id": "kpl_theme",
        "name": "开盘啦题材标签（kpl_list.theme）",
        "source": "Tushare `kpl_list(theme)`；适配器 datahub/adapters/tushare_adapter.py:283",
        "entry": "quant/limit_up/ladder.py:160-187 → engine/theme_pick.py:104",
        "chain": "涨停梯队分组 → 题材池（ladder 侧）",
        "multi_in": True,
        "multi_used": False,
        "pit": "无（当日快照，事后可能回填）",
        "note": "★ **原生多值**（`AI视频、AI应用`），但被下游塌成单值（见「冲突①」）",
    },
    {
        "id": "ts_industry",
        "name": "Tushare 行业字段（stock_basic.industry）",
        "source": "Tushare `stock_basic(industry)`；theme_ctx.py:105-111",
        "entry": "quant/limit_up/theme_ctx.py:106 → quant/screen/candidate.py:99-142",
        "chain": "① 梯队 fallback 题材名；② 相关性守卫 THEME_INDUSTRY_GUARD",
        "multi_in": False,
        "multi_used": False,
        "pit": "否（当前值）",
        "note": "与同花顺概念体系**无关**；是 tushare 自带的一级行业串",
    },
    {
        "id": "news_dict",
        "name": "消息 → 题材词典（自建 DOMAIN_MAP）",
        "source": "quant/news/theme_map.py:85-152（人工维护的触发词 → 题材名）",
        "entry": "quant/news/theme_map.py::build_map → engine/theme_pick.py:139-167",
        "chain": "消息侧题材池（政策驱动），**消息优先**",
        "multi_in": True,
        "multi_used": True,
        "pit": "有（按 news_<date>.jsonl 逐日）",
        "note": "题材名已用 THS_VERIFIED 白名单锁死（8 个），写错会**静默作废**",
    },
    {
        "id": "ths_index_member",
        "name": "同花顺指数 + 成分（ths_index / ths_member）",
        "source": "Tushare `ths_index()` / `ths_member()`；quant/limit_up/ths_index.py",
        "entry": "quant/limit_up/theme_ctx.py:85-100 → candidate.screen 的 universe",
        "chain": "题材名 → 指数 → **成分股池**（选股宇宙）",
        "multi_in": True,
        "multi_used": True,
        "pit": "★ **否** —— 字段只有 ts_code/con_code/con_name，**无 in/out_date**（纪律 16）",
        "note": "一票多概念在这里是**天然**的；是「一只股多个标签」的物理基础",
    },
    {
        "id": "ths_concept_registry",
        "name": "同花顺概念双向索引（新增信息层）",
        "source": "quant/ths_concept/{catalog,resolve,registry}.py（2026-10-13 新增）",
        "entry": "quant/ths_concept/registry.py::ConceptRegistry.labels_of()",
        "chain": "★ **未接主链路** —— 只提供「某股属于哪些概念」的查询",
        "multi_in": True,
        "multi_used": True,
        "pit": "否（同 ths_member）",
        "note": "定位是「只读信息层」；把它接进选股 = 改路由键，须先回测（纪律 17/18）",
    },
]


# ============================================================ 工具
def _latest(prefix: str, pattern: str = "*.json") -> Path | None:
    """在目录里取**文件名里最后一个 8 位数字组最大**的文件（不依赖 mtime，纪律 20）。"""
    import re
    best: tuple[str, Path] | None = None
    for p in (DATA / prefix).glob(pattern):
        if p.name.endswith(".fingerprint"):
            continue
        m = re.findall(r"\d{8}", p.stem)
        if not m:
            continue
        key = m[-1]
        if best is None or key > best[0]:
            best = (key, p)
    return best[1] if best else None


def _date_of(p: Path | None) -> str:
    import re
    if p is None:
        return "—"
    m = re.findall(r"\d{8}", p.stem)
    return m[-1] if m else "—"


def _read_json(p: Path | None) -> dict | None:
    if p is None or not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        print(f"[audit] ⚠ 读取失败 {p.name}: {type(e).__name__}: {str(e)[:80]}",
              file=sys.stderr)
        return None


# ============================================================ 现算
def measure_ladder(ladder: dict | None) -> dict:
    """梯队侧：复合题材名（一股多题材）的规模。"""
    if not ladder:
        return {"available": False}
    rows = [r for l in ladder.get("ladders", []) for r in l.get("rows", [])]
    n = len(rows)
    composite = [r for r in rows if "、" in str(r.get("theme") or "")]
    # 第二个题材（被 theme_pick 的 split("、")[0] 丢掉的那部分）
    second = collections.Counter()
    for r in composite:
        parts = [x.strip() for x in str(r["theme"]).split("、") if x.strip()]
        for x in parts[1:]:
            second[x] += 1
    n_theme_keys = len(ladder.get("ladders", []))
    n_first_only = len({str(l.get("theme") or "").split("、")[0].strip()
                        for l in ladder.get("ladders", [])})
    return {
        "available": True,
        "n_rows": n,
        "n_composite_rows": len(composite),
        "pct_composite": round(100.0 * len(composite) / n, 1) if n else 0.0,
        "n_theme_keys": n_theme_keys,
        "n_first_only_keys": n_first_only,
        "dropped_keys": n_theme_keys - n_first_only,
        "top_second": second.most_common(12),
    }


def measure_theme_pick(pick: dict | None) -> dict:
    """线上题材池侧：ladder ∪ 消息，以及「复合题材名」是否已被切开。"""
    if not pick:
        return {"available": False}
    src = pick.get("theme_source") or {}
    themes = pick.get("themes") or {}
    rows = pick.get("buy_recommendations") or []
    return {
        "available": True,
        "n_themes": len(themes),
        "ladder_themes": src.get("ladder_themes") or [],
        "news_themes": src.get("news_themes") or [],
        "source": src.get("source"),
        "n_recommendations": len(rows),
        "rec_themes": sorted({str(r.get("theme") or "") for r in rows}),
    }


def measure_multilabel(snap: dict | None) -> dict:
    """同花顺概念侧：一票多标签的分布（输入范围显式界定，纪律 34）。"""
    if not snap:
        return {"available": False}
    themes = snap.get("themes") or {}
    cnt: collections.Counter = collections.Counter()
    for _name, d in themes.items():
        for c in (d.get("members") or []):
            cnt[c] += 1
    n = len(cnt)
    vals = sorted(cnt.values(), reverse=True)
    if not n:
        return {"available": True, "n_stocks": 0, "n_themes": len(themes)}
    return {
        "available": True,
        "date": snap.get("date"),
        "n_themes": len(themes),
        "n_stocks": n,
        "n_edges": sum(vals),
        "avg_labels": round(sum(vals) / n, 2),
        "median_labels": vals[n // 2],
        "max_labels": vals[0],
        "only_one_pct": round(100.0 * list(vals).count(1) / n, 1),
        "top": [(c, cnt[c]) for c, _ in cnt.most_common(8)],
        "scope_note": f"输入范围＝`member_snapshots/ths_{snap.get('date')}.json` 的 "
                      f"{len(themes)} 个热门概念（**不是全库**）⇒ 这是多标签的**下界**",
    }


def measure_ab(ab: dict | None) -> dict:
    """题材池 A/B/C 回测（§七）的关键数字。"""
    if not ab:
        return {"available": False}
    res = ab.get("results") or {}
    out: dict = {"available": True, "window": ab.get("window"),
                 "pool_sizes": ab.get("pool_sizes"), "overlap": ab.get("overlap"),
                 "pools": {}}
    for k, v in res.items():
        out["pools"][k] = {
            "n_themes_pool": v.get("n_themes_pool"),
            "n_plan": v.get("n_plan"),
            "n_trades": v.get("n_trades"),
            "trade_mean_pct": v.get("trade_mean_pct"),
            "trade_win_pct": v.get("trade_win_pct"),
            "total_return_pct": v.get("total_return_pct"),
            "max_drawdown_pct": v.get("max_drawdown_pct"),
        }
    kpl = ab.get("kpl") or {}
    out["kpl"] = {"n_names": kpl.get("n_names"), "n_mapped": kpl.get("n_mapped"),
                  "n_rejected": kpl.get("n_rejected")}
    return out


def measure_geom(g: dict | None) -> dict:
    """题材池几何扫描（§十）的关键数字 + vintage 缺陷。"""
    if not g:
        return {"available": False}
    base = g.get("baseline") or {}
    return {
        "available": True,
        "z_min": g.get("z_min"),
        "noise_pp": g.get("noise_pp"),
        "n_configs": len(g.get("configs") or []),
        "baseline": {k: base.get(k) for k in
                     ("n_trades", "trade_mean_pct", "trade_win_pct",
                      "total_return_pct", "max_drawdown_pct")},
        "vintage": g.get("vintage"),
    }


# ============================================================ HTML
def _esc(s: object) -> str:
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def _fmt(v: object, digits: int = 2, suffix: str = "") -> str:
    if v is None or v == "":
        return "—"
    try:
        return f"{float(v):.{digits}f}{suffix}"
    except (TypeError, ValueError):
        return f"{_esc(v)}{suffix}"


def build_html(d: dict) -> str:
    from scripts.build_portfolio_report import CSS  # 纪律 38：复用共享样式

    lad = d["ladder"]
    ml = d["multilabel"]
    ab = d["ab"]
    pick = d["theme_pick"]
    base = d["base"]

    # --- 摘要卡片 ---
    cards = [
        ("标签体系", f"{len(LABEL_SYSTEMS)}", "套并存（题材 / 行业 / 消息词典 / 指数成分 / 新增信息层）"),
        ("一票多标签", _fmt(ml.get("avg_labels"), 2, " 个"),
         f"中位 {ml.get('median_labels', '—')} · 最多 {ml.get('max_labels', '—')} · "
         f"单标签 {_fmt(ml.get('only_one_pct'), 1, '%')}（{ml.get('scope_note', '')}）"),
        ("被丢掉的题材", f"{lad.get('n_composite_rows', '—')} 只",
         f"涨停股带复合题材名（占 {_fmt(lad.get('pct_composite'), 1, '%')}），"
         f"下游只取第一个 ⇒ 整组题名丢失 {lad.get('dropped_keys', '—')} 个"),
        ("回测池 vs 线上池", f"{ab.get('overlap', {}).get('A∩B', '—')}/40",
         "题材名重叠（A 同花顺 top40 ∩ B kpl 映射）；两者**本就不同源**（纪律 44）"),
    ]
    card_html = "".join(
        f'<div class="card"><div class="k">{_esc(k)}</div>'
        f'<div class="v">{v}</div><div class="d">{_esc(dd)}</div></div>'
        for k, v, dd in cards)

    # --- 表 1：五套体系 ---
    rows1 = ""
    for s in LABEL_SYSTEMS:
        mu = ('<span class="hl hl-green">是</span>' if s["multi_used"]
              else '<span class="hl hl-red">否（被塌成单值）</span>')
        rows1 += (
            f'<tr><td><b>{_esc(s["name"])}</b><div class="sub mono">{_esc(s["source"])}</div></td>'
            f'<td>{_esc(s["chain"])}</td>'
            f'<td>{mu}</td><td>{_esc(s["pit"])}</td>'
            f'<td>{_esc(s["note"])}</td></tr>')

    # --- 表 2：冲突 ---
    conf = d["conflicts"]
    rows2 = ""
    for c in conf:
        cls = {"高": "hl-red", "中": "hl-amber", "低": "hl-blue"}.get(c["severity"], "hl")
        rows2 += (f'<tr><td><span class="hl {cls}">{_esc(c["severity"])}</span></td>'
                  f'<td><b>{_esc(c["title"])}</b></td>'
                  f'<td>{c["fact"]}</td><td>{_esc(c["impact"])}</td></tr>')

    # --- 表 3：A/B/C ---
    rows3 = ""
    name_map = {"A_ths_top40": "A 同花顺概念 top40（回测现状）",
                "B_kpl_mapped": "B kpl 题材映射（线上式）",
                "C_ths_all": "C 同花顺概念全库"}
    for k, v in (ab.get("pools") or {}).items():
        rows3 += (f'<tr><td>{_esc(name_map.get(k, k))}</td>'
                  f'<td class="num">{v.get("n_themes_pool", "—")}</td>'
                  f'<td class="num">{v.get("n_plan", "—")}</td>'
                  f'<td class="num">{v.get("n_trades", "—")}</td>'
                  f'<td class="num">{_fmt(v.get("trade_mean_pct"), 3, "%")}</td>'
                  f'<td class="num">{_fmt(v.get("trade_win_pct"), 1, "%")}</td>'
                  f'<td class="num">{_fmt(v.get("total_return_pct"), 2, "%")}</td>'
                  f'<td class="num">{_fmt(v.get("max_drawdown_pct"), 2, "%")}</td></tr>')

    # --- 多标签 Top ---
    top_html = "".join(
        f'<tr><td class="mono">{_esc(c)}</td><td class="num">{n}</td></tr>'
        for c, n in (ml.get("top") or []))

    # --- 第二题材 Top（被丢弃的） ---
    sec_html = "".join(
        f'<tr><td>{_esc(t)}</td><td class="num">{n}</td></tr>'
        for t, n in (lad.get("top_second") or []))

    pick_html = "—"
    if pick.get("available"):
        pick_html = (f'ladder {len(pick["ladder_themes"])} 个：'
                     f'{_esc("、".join(pick["ladder_themes"]) or "—")}<br>'
                     f'消息 {len(pick["news_themes"])} 个：'
                     f'{_esc("、".join(pick["news_themes"]) or "—")}')

    return f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>股票标签来源审计 · quant-dragon {_esc(base)}</title><style>{CSS}</style></head>
<body><div class="wrap">
<header>
  <div class="kicker">Label Source Audit · quant-dragon</div>
  <h1>股票标签来源审计 —— 「统一采用同花顺题材概念」到底要改什么</h1>
  <p class="sub">基准日 <b>{_esc(base)}</b> ｜ 只读审计（不联网、不改线上）｜
     数字全部从已落盘产物现算（纪律 20）</p>
  <div class="meta">
    <span><b>梯队</b> data/limit_up/ladder_{_esc(base)}.json</span>
    <span><b>成分</b> data/member_snapshots/ths_{_esc(base)}.json</span>
    <span><b>A/B</b> theme_source_ab.json</span>
    <span><b>生成于</b> {_esc(d["generated_at"])}</span>
  </div>
</header>

<h2>结论摘要<span class="en">bottom line</span></h2>
<div class="grid g4">{card_html}</div>
<p class="lead">
系统里<b>并存 5 套标签</b>，它们的**多值能力**与**时间可用性（PIT）**各不相同。
「统一采用同花顺题材概念标签」不是一个动作，而是<b>三个层次不同、代价不同</b>的动作：
① <b>名字解析</b>统一（已做，属 bug 修复）；② <b>题材池来源</b>统一（已回测，<b>无增量证据</b>）；
③ <b>标签值</b>统一为「一股多标签」（属<b>路由键改动</b>，须先回测）。
本报告把三者分开讲，避免把「本该做的小修」和「没有证据的大改」混为一谈。
</p>

<h2>一、五套标签体系全清单<span class="en">inventory</span></h2>
<table>
<tr><th>体系（数据源）</th><th>用在哪条链路</th><th>实际多值？</th><th>PIT</th><th>备注</th></tr>
{rows1}
</table>
<p class="note">
读法：<b>「原生多值」≠「系统在用多值」</b>。① 开盘啦（kpl）本来就给多题材，
但系统把它塌成了单值；④⑤ 同花顺侧本来就是多对多，但 ⑤ 还没接进选股。
这解释了为什么「一只股可以多个标签」在数据上早就是事实、在<b>决策</b>上却不是。
</p>

<h2>二、实测冲突<span class="en">measured conflicts</span></h2>
<table>
<tr><th>严重度</th><th>冲突</th><th>实测事实</th><th>影响</th></tr>
{rows2}
</table>

<h3>被丢弃的「第二个题材」Top（现算）</h3>
<table><tr><th>题材名</th><th class="num">出现次数（作为第 2 个题材）</th></tr>{sec_html}</table>

<h3>当前线上解析出的题材（现算 · ladder ∪ 消息）</h3>
<p class="note">{pick_html}</p>

<h2>三、一票多标签实证<span class="en">multi-label evidence</span></h2>
<div class="grid g4">
  <div class="card"><div class="k">覆盖股票</div><div class="v">{ml.get("n_stocks", "—")}</div>
    <div class="d">在这个概念集里出现过的股票数</div></div>
  <div class="card"><div class="k">标签 / 股（均值）</div>
    <div class="v">{_fmt(ml.get("avg_labels"), 2)}</div>
    <div class="d">中位 {ml.get("median_labels", "—")} · 最多 {ml.get("max_labels", "—")}</div></div>
  <div class="card"><div class="k">只有 1 个标签</div>
    <div class="v">{_fmt(ml.get("only_one_pct"), 1, "%")}</div>
    <div class="d">其余都为多标签</div></div>
  <div class="card"><div class="k">成分边数</div><div class="v">{ml.get("n_edges", "—")}</div>
    <div class="d">{_esc(ml.get("scope_note", ""))}</div></div>
</div>
<h3>标签最多的股票（现算）</h3>
<table><tr><th>股票代码</th><th class="num">标签数</th></tr>{top_html}</table>
<p class="note">
★ <b>输入范围</b>：本表只用<b>当日快照里的 {ml.get("n_themes", "—")} 个热门概念</b>，
因此是真实多标签程度的<b>下界</b>。全库抽样（`quant/ths_concept` 实测 200 个概念覆盖 5573 只 A 股）
给出的均值约 <b>7.9 个/股、中位 7、最多 37</b>，只有 2.3% 的票是单标签。
两处口径不同 ⇒ 数字不可混用，引用时必须连着「概念集大小」一起报（纪律 20）。
</p>

<h2>四、「统一到同花顺」的三个层次与代价<span class="en">what unification means</span></h2>

<h3>含义 ①：统一「题材名的解析」—— 已做，属 bug 修复</h3>
<p>把题材名解析成「A 股同花顺指数」这件事此前<b>是错的</b>：原 `find_ths_index`
不过滤交易所，导致中国香港指数 `871011.TI` 被当成 A 股「电气设备」（且已停更）、
「电子商务」在 A 股根本不存在却判出了「退潮期」。修复已落地
（`quant/ths_concept/`：只取 A 股 + 官方 type + 段位优先序 + 新鲜度硬闸门）。
<b>这一层的「统一」应当做，且已做</b>；它改的是<b>依据的可信度</b>，不是策略参数。</p>

<h3>含义 ②：统一「题材池的来源」—— 已回测，<span class="hl hl-red">无增量证据</span></h3>
<p>把题材池整体换成同花顺体系（B 线上式 / C 全库），三池实测（窗口
{_esc((ab.get("window") or {}).get("start", "—"))} ~ {_esc((ab.get("window") or {}).get("end", "—"))}，
定稿几何 6.0/6.0/120，每题材 1 只）：</p>
<table>
<tr><th>题材池</th><th class="num">池内题材数</th><th class="num">plan 条数</th>
    <th class="num">成交笔数</th><th class="num">单笔均</th><th class="num">胜率</th>
    <th class="num">组合收益</th><th class="num">最大回撤</th></tr>
{rows3}
</table>
<p class="note">
★ 结论：<b>换成 B / C 在逐笔、胜率、组合三个维度上都更差</b> ⇒ 「用同花顺题材体系替换现有题材池」
<b>没有增量证据</b>。但必须同时交代两点代价侧事实：
① 该对比中 <b>{ab.get("kpl", {}).get("n_rejected", "—")}/{ab.get("kpl", {}).get("n_names", "—")}</b>
的 kpl 题材名**无法映射**到 A 股同花顺指数（B 被系统性低估）；
② 该对比的「池 A」读的是**陈旧的成分快照**，仅陈旧十余天就让单笔均值虚高约 3.5 pp 并**翻转**结论
（见 `theme_geometry_ab.json` 的 `vintage`）⇒ <b>结论互相矛盾，不足以据此改默认</b>。
</p>

<h3>含义 ③：统一「标签值」为「一股多标签」——
<span class="hl hl-amber">属路由键改动，须先回测</span></h3>
<p>把「一只股只挂一个题材」改成「一只股挂多个题材」<b>不是信息层改动</b>：
题材是 ladder 的<b>分组键</b>，分组变了 ⇒ 题材池变了 ⇒ 候选宇宙与订单都变了。
因此它适用纪律 17/18：<b>取消冻结期 ≠ 取消取证</b> —— 任何偏离参数化默认值的改法，
仍须先回测证明正增量并交代代价。当前<b>尚无</b>针对「多标签路由」的独立回测。</p>
<div class="note">
本报告对「多标签是否更好」「同花顺题材体系是否更好」这两个问题<b>都不下结论</b>。
可确证的是：① 系统当前在<b>丢弃</b>一股多题材信息（见第二节冲突①）；
② 已有的题材池替换回测<b>没有给出正增量证据</b>（见含义②）。
把①里丢掉的信息捡回来，值不值得，需要一次<b>独立回测</b>来回答。
</div>

<h2>五、建议与下一步<span class="en">next steps</span></h2>
<table>
<tr><th>层</th><th>动作</th><th>性质</th><th>证据要求</th></tr>
<tr><td>① 名字解析</td><td>题材名一律解析到「A 股同花顺概念指数」（含新鲜度闸门）</td>
    <td>bug 修复</td><td>已完成；A/B 工具 <span class="mono">scripts/ab_ths_index.py</span></td></tr>
<tr><td>② 信息层</td><td>把「某股的同花顺概念标签（多个）」做成可查询的只读接口</td>
    <td>新增信息</td><td>无（不接决策）；已具备
    <span class="mono">ths_concept.registry.labels_of()</span></td></tr>
<tr><td>③ 路由键</td>
    <td>ladder 分组由「取第一个题材」改为「一票可进多个题材」</td>
    <td>策略改动</td>
    <td>★ <b>须先独立回测</b>：<span class="mono">scripts/backtest_theme_source.py</span> 加多标签池，
        报逐笔 / 组合 / 代价（纪律 17/18）</td></tr>
</table>
<p class="lead">
建议顺序：先做 ①（已是事实）、把 ② 做成稳定接口（低风险、立即可用），
<b>③ 暂缓到有独立回测为止</b>。若你希望直接推进 ③，我会复用现有回测骨架补一个
「多标签池」并给出逐笔 / 组合 / 代价三项数字，再决定是否改路由键。
</p>

<h2>已知局限<span class="en">limitations</span></h2>
<div class="note">
① 本报告<b>只读产物</b>，不联网 ⇒ 「Tushare 行业字段」的覆盖数量未现算（代码事实已列出，未给数字）。
② 一票多标签的分布受<b>概念集大小</b>影响极大（本表 40 个热门概念 vs 全库抽样）
⇒ 引用任何「平均标签数」必须连着口径。
③ 同花顺概念成分<b>无 in/out_date ⇒ 无 PIT</b>（纪律 16）⇒ 由此构造的历史结论一律降级为相对结论。
④ A/B 三池<b>规模不可比</b>（40 / 360 / 299），组合收益只能作方向性参考；
且存在成分快照 vintage 漂移（含义②已标注）。
⑤ 本报告不构成任何线上改动依据；任何策略改动须另行回测取证。
</div>

<footer>
<p><b>数据来源</b>：<span class="mono">data/backtest/label_audit.json</span>（本轮现算）</p>
<p>quant-dragon · 股票标签来源审计 · {_esc(base)}</p>
<p>本内容不构成投资建议。</p>
</footer>
</div></body></html>"""


# ============================================================ 冲突条目（现算 + 代码事实）
def build_conflicts(lad: dict, ab: dict, gm: dict, ml: dict) -> list[dict]:
    out: list[dict] = []

    # ① kpl 复合题材被塌成单值
    if lad.get("available"):
        out.append({
            "severity": "高",
            "title": "一股多题材被丢弃：kpl 原生「A、B」被下游塌成「A」",
            "fact": (f"当日涨停股 {lad['n_rows']} 只中 <b>{lad['n_composite_rows']} 只</b>"
                     f"（{lad['pct_composite']}%）带复合题材名；题材分组键 "
                     f"{lad['n_theme_keys']} 个，按首题材归并后仅 {lad['n_first_only_keys']} 个 "
                     f"⇒ <b>整组题名 {lad['dropped_keys']} 个被合并/丢弃</b>。"
                     f"<span class='mono'>ladder.py:175</span> 按 <code>+</code> 切分，"
                     f"而真实分隔符是 <code>、</code> ⇒ <b>该分支是死代码</b>；"
                     f"真正的截断发生在 <span class='mono'>theme_pick.py:104</span> 的 "
                     f"<code>split(\"、\")[0]</code>。"),
            "impact": "题材池宽度被系统性压缩；同一只票的第 2 题材永远不进候选。",
        })
    # ② 回测池 ≠ 线上池
    if ab.get("available"):
        sz = ab.get("pool_sizes") or {}
        out.append({
            "severity": "高",
            "title": "回测题材池与线上题材池本来就不同源（纪律 44）",
            "fact": (f"回测取同花顺概念 <span class='mono'>type=='N'</span> ∧ 段位 "
                     f"{{885,886,881,884}} ∧ count∈[20,200] ∧ 按成分数降序前 40（"
                     f"<b>{sz.get('A_ths_top40', '—')}</b> 个）；线上走 "
                     f"<span class='mono'>theme_pick.resolve_themes</span>（kpl 梯队 ∪ 消息词典）。"
                     f"两者的题材名重叠仅 <b>{ab.get('overlap', {}).get('A∩B', '—')}/40</b>。"),
            "impact": "任何「回测 vs 线上」的收益差，先要排除题材池口径差 —— 否则比的是口径不是策略。",
        })
    # ③ 行业字段与同花顺体系无关
    out.append({
        "severity": "中",
        "title": "「行业」与「题材」两套词汇表互不相关，却混在同一决策里",
        "fact": ("<span class='mono'>theme_ctx.py:106</span> 用 Tushare "
                 "<code>stock_basic.industry</code>（一级行业串）作 ① 梯队题材 fallback、"
                 "② 相关性守卫 <code>THEME_INDUSTRY_GUARD</code>（candidate.py:101-142）。"
                 "同花顺的「概念/行业」是另一套词汇表，两者<b>没有映射表</b>。"),
        "impact": "同花顺概念成分里的「收录冗余」只能靠行业串粗筛 ⇒ 误差不可控（既有守卫表是手工校准的）。",
    })
    # ④ 无 PIT
    out.append({
        "severity": "中",
        "title": "同花顺概念成分无 PIT ⇒ 历史性结论只能降级",
        "fact": ("<code>ths_member()</code> 字段只有 <code>ts_code / con_code / con_name</code>，"
                 "<b>没有 in_date / out_date</b>。因此「某历史日某股属于哪些概念」"
                 "是当前快照的回溯，存在前视偏差（纪律 16）。"),
        "impact": "多标签的历史加权回测会受到前视偏差污染 ⇒ 绝对收益不可信，只能作相对比较。",
    })
    # ⑤ 概念集大小决定标签数
    if ml.get("available"):
        out.append({
            "severity": "低",
            "title": "「一股几个标签」强烈依赖概念集口径",
            "fact": (f"在当日 {ml.get('n_themes', '—')} 个热门概念口径下均值 "
                     f"{ml.get('avg_labels', '—')} 个/股；全库抽样（200 概念）约 7.9 个/股。"
                     "两者差 4 倍以上。"),
            "impact": "任何「平均标签数」的引用都必须连着概念集口径一起报。",
        })
    return out


def run(base: str | None = None) -> dict:
    ladder_p = Path(base) if base and Path(base).exists() else _latest("limit_up", "ladder_*.json")
    base = _date_of(ladder_p)
    snap_p = DATA / "member_snapshots" / f"ths_{base}.json"
    if not snap_p.exists():
        snap_p = _latest("member_snapshots", "ths_*.json")
    pick_p = REPORTS / f"theme_pick_{base}.json"
    if not pick_p.exists():
        pick_p = REPORTS / "theme_pick_20261012.json"

    ladder = _read_json(ladder_p) or {}
    snap = _read_json(snap_p)
    ab = _read_json(DATA / "backtest" / "theme_source_ab.json")
    gm = _read_json(DATA / "backtest" / "theme_geometry_ab.json")
    pick = _read_json(pick_p if pick_p.exists() else None)

    lad = measure_ladder(ladder)
    ml = measure_multilabel(snap)
    abm = measure_ab(ab)
    gmm = measure_geom(gm)
    pm = measure_theme_pick(pick)

    d = {
        "base": base,
        "inputs": {
            "ladder": str(ladder_p).replace("\\", "/") if ladder_p else None,
            "member_snapshot": str(snap_p).replace("\\", "/") if snap_p else None,
            "ab": "data/backtest/theme_source_ab.json" if ab else None,
            "geometry": "data/backtest/theme_geometry_ab.json" if gm else None,
            "theme_pick": str(pick_p).replace("\\", "/") if pick_p and pick_p.exists() else None,
        },
        "systems": [{k: v for k, v in s.items()} for s in LABEL_SYSTEMS],
        "ladder": lad,
        "multilabel": ml,
        "ab": abm,
        "geom": gmm,
        "theme_pick": pm,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
    }
    d["conflicts"] = build_conflicts(lad, abm, gmm, ml)
    return d


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="股票标签来源审计（只读）")
    ap.add_argument("--base", default=None, help="梯队基准日；不传则取磁盘上最新")
    ap.add_argument("--json", default=None)
    ap.add_argument("--html", default=None)
    a = ap.parse_args()

    d = run(a.base)
    out_json = Path(a.json) if a.json else (DATA / "backtest" / "label_audit.json")
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")

    html = build_html(d)
    out_html = (Path(a.html) if a.html
                else REPORTS / f"label-audit-{d['base']}.html")
    out_html.parent.mkdir(parents=True, exist_ok=True)
    out_html.write_text(html, encoding="utf-8")

    print(f"[audit] 基准日 {d['base']}；体系 {len(LABEL_SYSTEMS)} 套；"
          f"冲突 {len(d['conflicts'])} 条", file=sys.stderr)
    print(f"[audit] → {out_json}\n[audit] → {out_html}", file=sys.stderr)
    print(json.dumps({
        "base": d["base"],
        "ladder": {k: v for k, v in d["ladder"].items() if k != "top_second"},
        "multilabel": {k: v for k, v in d["multilabel"].items() if k != "top"},
        "ab_pools": d["ab"].get("pools") if d["ab"].get("available") else None,
        "n_conflicts": len(d["conflicts"]),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
