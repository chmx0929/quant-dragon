#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""★ P2-2 消息驱动的**题材发现**指标（信息类，**不参与选股排序**）。

为什么要换指标（Round 5 报告原文的意思）
---------------------------------------
用户初衷是「**因为政策/利好触发选股**」。但此前的 A/B 实测是**用收益做指标**
（6 配置 Δ(B−A) 4 正 2 负、无单调性 ⇒ **无统计证据**）。而消息的价值本来就不该
只体现在「同样持有期的收益」上 —— 政策消息最该有价值的地方是「**更早发现题材**」。
所以本脚本换成三个**发现能力**指标：

  ① 消息路径**独家率先发现**的题材占比
  ② 两路径发现同一题材的**天数差**分布
  ③ 消息题材在「启动期」被命中的比例

★ 本脚本产出的是**题材发现能力**的结论，**不能**当收益证明；
  若测出消息并不领先，正确做法是**如实记录**「消息未带来题材发现优势」。

★ 策略冻结期（旧版 README §18）合规性
--------------------------------
本脚本是**信息类**指标：只读数据、只写一个独立 JSON + 一份 HTML 报告，
**不参与任何选股排序、不改任何线上闸门、不写 `data/live/` 与 `data/levels/`**。

数据来源（★ 不采集新数据、不重跑回测）
-------------------------------------
  · 涨停名单  `data/backtest/cache/limits_<s>_<e>.pkl`   ← `backtest_ab_tx.load_limits` 的缓存
  · 板块成分  `data/backtest/cache/portfolio_themes_40.pkl` ← `backtest_portfolio.load_themes_cached` 的缓存
  · 政策消息  `data/news/backfill/news_<date>.jsonl`（离线）→ `quant.news.theme_map.build_map`
  · 政策题材成分：首次运行时联网解析（THS 指数），**结果落盘缓存** ⇒ 之后完全离线。

★ 与既有 A/B 回测的关系：**同一批题材集合、同一个窗口**，只是换一个观察角度
  （把「收益差」换成「首次出现的先后」）。**不重跑组合模拟**。

用法
----
  E:/anaconda3/python.exe scripts/news_discovery_metrics.py
  E:/anaconda3/python.exe scripts/news_discovery_metrics.py --no-network
  E:/anaconda3/python.exe scripts/news_discovery_metrics.py --start 20251001 --end 20260930
"""
from __future__ import annotations

import argparse
import json
import pickle
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config.settings import DATA_DIR  # noqa: E402

CACHE_DIR = DATA_DIR / "backtest" / "cache"
OUT_DIR = ROOT / "reports"
#: 政策题材成分解析结果（首次联网，之后离线；键=题材名，值=成分股代码列表）
POLICY_MEMBERS_CACHE = CACHE_DIR / "news_discovery_policy_members.json"

#: ③ 的分桶阈值 —— 与 `quant/limit_up/stage.py` 的判据**同向**的**降级代理**。
#  ★ 为什么是「降级」：stage 的正式判据还要用「最高几板 / 真实炸板率」，
#    而离线缓存里只有涨停名单（无 limit_times）⇒ 这里只能用**涨停家数**近似。
#    代理口径必须在报告里如实标注（见 limitations）。
BUCKET_IGNITION_MAX = 2      # 涨停 1~2 家 → 启动期
BUCKET_EARLY_MAX = 5         # 涨停 3~5 家 → 发酵期；>5 → 中后期

BUCKET_OFF = "未启动"
BUCKET_IGN = "启动期"
BUCKET_EARLY = "发酵期"
BUCKET_LATE = "中后期"
BUCKET_UNKNOWN = "成分未知"


# ============================================================ 纯函数（自检锁定）
def trading_index(days: list[str]) -> dict[str, int]:
    """交易日 → 序号（用于算「天数差」）。"""
    return {d: i for i, d in enumerate(days)}


def first_seen(days: list[str], day_sets: dict[str, set],
               want: set[str]) -> dict[str, str]:
    """`{题材: 首次出现的交易日}`（只统计 `want` 里的题材）。

    ★ 确定性：按 `days` 顺序扫描，首次命中即写，不依赖 set 迭代顺序。
    """
    first: dict[str, str] = {}
    for d in days:                                   # 已排序
        for t in sorted(day_sets.get(d) or ()):      # ★ 排序 → 同一天内也确定
            if t in want and t not in first:
                first[t] = d
    return first


def ladder_up_counts(days: list[str], limits_by_day: dict[str, set],
                     members_by_theme: dict[str, set],
                     min_up: int = 1) -> dict[str, dict[str, int]]:
    """`{交易日: {题材: 当日涨停家数}}`（只保留 ≥ `min_up` 的题材）。

    ★ `min_up` 不是可有可无的参数（2026-10-04 实测）：
      `min_up=1` 时，银行 / 证券 / 半导体 这类**大盘行业**几乎每天都有 1 家涨停
      ⇒ `ladder_first` 必然落在窗口开头 ⇒ 「量价更早发现」变成**同义反复**，
      指标 ①② 会系统性**低估**消息。线上题材活跃门槛是 `min_limit=3`
      （`backtest_plan_portfolio.build_plans`），故默认对齐 3，并给出敏感性表。
    """
    out: dict[str, dict[str, int]] = {}
    for d in days:
        lim = limits_by_day.get(d) or set()
        row: dict[str, int] = {}
        for t in sorted(members_by_theme):
            n = len(lim & (members_by_theme[t] or set()))
            if n >= max(1, int(min_up)):
                row[t] = n
        out[d] = row
    return out


def bucket_of(up: int | None) -> str:
    """由「当日涨停家数」映射到阶段桶（降级代理，见模块顶部说明）。"""
    if up is None:
        return BUCKET_UNKNOWN
    if up <= 0:
        return BUCKET_OFF
    if up <= BUCKET_IGNITION_MAX:
        return BUCKET_IGN
    if up <= BUCKET_EARLY_MAX:
        return BUCKET_EARLY
    return BUCKET_LATE


def _dist(vals: list[int]) -> dict:
    """整数序列的分位分布（确定性：先排序）。"""
    if not vals:
        return {"n": 0}
    v = sorted(vals)

    def _q(p: float) -> float:
        if len(v) == 1:
            return float(v[0])
        pos = p * (len(v) - 1)
        lo = int(pos)
        hi = min(lo + 1, len(v) - 1)
        frac = pos - lo
        return round(v[lo] * (1 - frac) + v[hi] * frac, 2)

    return {
        "n": len(v), "min": v[0], "p25": _q(0.25), "median": _q(0.5),
        "p75": _q(0.75), "max": v[-1], "mean": round(sum(v) / len(v), 2),
        "gt0": sum(1 for x in v if x > 0), "eq0": sum(1 for x in v if x == 0),
        "lt0": sum(1 for x in v if x < 0),
    }


def compute_metrics(days: list[str], news_by_day: dict[str, set],
                    members_by_theme: dict[str, set],
                    limits_by_day: dict[str, set], min_up: int = 3) -> dict:
    """核心：三个「题材发现」指标（纯函数，输入全部来自磁盘/内存，无网络）。

    定义（**锁定，改动需同步改报告与自检**）
    -------------------------------------
    · `news_first[t]`  : t 首次出现在**政策消息**里的交易日（窗口内）
    · `ladder_first[t]`: t 首次**单日涨停家数 ≥ `min_up`** 的交易日
    · 可评估题材 `E`   : 成分股已知（能算涨停家数）的题材

    ① 独家率先发现
        `分母` = E ∩ 有 news_first 的题材（即「消息路径确实提出过」的题材）
        `分子` = 其中 news_first **严格早于** ladder_first（或量价侧从未达标）的题材
    ② 天数差分布
        `both` = news_first 与 ladder_first 都存在的题材
        `lead[t] = idx(ladder_first) − idx(news_first)`（**正 = 消息更快**）
    ③ 消息命中日的题材位置
        事件 = {(d, t) : t ∈ news_by_day[d] ∧ t ∈ E}
        桶别 = 由当日涨停家数映射（未启动 / 启动期 / 发酵期 / 中后期）
    """
    idx = trading_index(days)
    ev = sorted(set(members_by_theme))                       # 可评估题材
    news_all: set[str] = {t for d in days for t in (news_by_day.get(d) or ())}
    news_ev = sorted(news_all & set(ev))                     # 可评估 ∧ 消息出现过
    news_unresolved = sorted(news_all - set(ev))             # 成分未知
    board_only = sorted(set(ev) - set(news_all))             # 量价侧独有

    news_sets = {d: (news_by_day.get(d) or set()) for d in days}
    ladder = ladder_up_counts(days, limits_by_day, members_by_theme, min_up=min_up)
    ladder_sets = {d: set(v.keys()) for d, v in ladder.items()}

    nf = first_seen(days, news_sets, set(news_ev))
    lf = first_seen(days, ladder_sets, set(ev))

    # ---- ① 独家率先发现 ----
    news_first_earlier = sorted(
        t for t in news_ev
        if t in nf and (t not in lf or idx[nf[t]] < idx[lf[t]]))
    news_exclusive = sorted(t for t in news_ev if t in nf and t not in lf)
    ladder_first_earlier = sorted(
        t for t in ev
        if t in lf and (t not in nf or idx[lf[t]] < idx[nf[t]]))
    m1 = {
        "denominator": len(news_ev),
        "numerator": len(news_first_earlier),
        "ratio": (round(len(news_first_earlier) / len(news_ev), 4)
                  if news_ev else None),
        "news_first_earlier": news_first_earlier,
        "of_which_ladder_never": len(news_exclusive),
        "news_exclusive": news_exclusive,
        # 反向：量价侧率先的题材（若这条明显更大，说明「消息不领先」）
        "ladder_denominator": len([t for t in ev if t in lf]),
        "ladder_first_earlier_n": len(ladder_first_earlier),
        "ladder_first_earlier": ladder_first_earlier,
        "unresolved_themes": news_unresolved,
        "board_only_themes_n": len(board_only),
    }

    # ---- ② 天数差分布 ----
    both = sorted(t for t in LADDER_BOTH(nf, lf))
    lead = {t: idx[lf[t]] - idx[nf[t]] for t in both}
    m2 = {
        "n_both": len(both),
        "dist": _dist([lead[t] for t in both]),
        "per_theme": [{"theme": t, "news_first": nf[t], "ladder_first": lf[t],
                       "lead_days": lead[t], "news_first_idx": idx[nf[t]],
                       "ladder_first_idx": idx[lf[t]]} for t in both],
    }
    del lead

    # ---- ③ 消息命中日的题材位置 ----
    events = []
    # ★ ③ 必须用**原始**涨停家数（min_up=1），不能用上面按 `min_up` 过滤过的 `ladder` ——
    #   否则「1~2 家」的题材会被算成 0 家，整批落进「未启动」桶（2026-10-04 实测踩到：
    #   min_up=3 时 启动期 桶恒为 0，看似「消息全在启动前命中」，实为口径错误）。
    ladder_raw = ladder_up_counts(days, limits_by_day, members_by_theme, min_up=1)
    for d in days:
        for t in sorted(news_sets.get(d) or ()):
            if t not in set(ev):
                events.append({"date": d, "theme": t, "up": None,
                               "prev_up": None, "bucket": BUCKET_UNKNOWN,
                               "first_active": False})
                continue
            up = ladder_raw[d].get(t, 0)
            p = days[idx[d] - 1] if idx[d] > 0 else None
            prev_up = (ladder_raw.get(p, {}).get(t, 0) if p else 0)
            events.append({
                "date": d, "theme": t, "up": up, "prev_up": prev_up,
                "bucket": bucket_of(up), "first_active": bool(up > 0 and prev_up == 0),
            })
    known = [e for e in events if e["bucket"] != BUCKET_UNKNOWN]
    buckets: dict[str, int] = {}
    for e in known:
        buckets[e["bucket"]] = buckets.get(e["bucket"], 0) + 1
    lead_early = sum(v for k, v in buckets.items()
                     if k in (BUCKET_OFF, BUCKET_IGN))
    # 首次命中事件（每题材一条）—— 避免「同一题材反复命中」放大样本
    first_event: dict[str, dict] = {}
    for e in known:
        if e["theme"] not in first_event:
            first_event[e["theme"]] = e
    fe = [first_event[t] for t in sorted(first_event)]
    fe_buckets: dict[str, int] = {}
    for e in fe:
        fe_buckets[e["bucket"]] = fe_buckets.get(e["bucket"], 0) + 1
    m3 = {
        "n_events": len(events),
        "n_known_events": len(known),
        "n_unknown_events": len(events) - len(known),
        "buckets": {k: buckets[k] for k in sorted(buckets)},
        "lead_or_ignition_n": lead_early,
        "lead_or_ignition_ratio": (round(lead_early / len(known), 4)
                                   if known else None),
        "first_hit_buckets": {k: fe_buckets[k] for k in sorted(fe_buckets)},
        "n_first_hits": len(fe),
        "per_theme_first": [{"theme": e["theme"], "date": e["date"],
                             "up": e["up"], "bucket": e["bucket"]} for e in fe],
    }

    return {
        "window": {"start": days[0], "end": days[-1], "days": len(days)},
        "min_up": int(min_up),
        "universe": {
            "evaluable_themes": len(ev),
            "news_themes": len(news_all),
            "news_evaluable": len(news_ev),
            "news_unresolved": news_unresolved,
            "board_only_n": len(board_only),
        },
        "m1_exclusive_lead": m1,
        "m2_lead_days": m2,
        "m3_hit_stage": m3,
        "news_themes_by_day": {d: sorted(news_sets[d]) for d in days
                               if news_sets.get(d)},
    }


def LADDER_BOTH(nf: dict[str, str], lf: dict[str, str]) -> list[str]:
    """两路径都发现过的题材（① 的补充统计也复用它）。"""
    return sorted(t for t in nf if t in lf)


# ============================================================ 数据加载
def _pick_cache(pattern: str) -> Path | None:
    """在同一模式的多个缓存里选「覆盖最广」的那份（按文件内条目数）。"""
    best: tuple[int, Path] | None = None
    for p in sorted(CACHE_DIR.glob(pattern)):
        try:
            with p.open("rb") as fh:
                d = pickle.load(fh)
            n = len(d)
        except Exception as e:  # noqa: BLE001
            print(f"[disc] ⚠ 缓存不可读，跳过 {p.name}: "
                  f"{type(e).__name__}: {str(e)[:60]}", file=sys.stderr)
            continue
        if best is None or n > best[0]:
            best = (n, p)
    return best[1] if best else None


def load_limits() -> tuple[dict[str, set], Path]:
    p = _pick_cache("limits_*.pkl")
    if p is None:
        raise FileNotFoundError(
            f"未找到涨停名单缓存（{CACHE_DIR}/limits_*.pkl）—— "
            f"请先跑一次 scripts/backtest_ab_tx.py（它会落该缓存）")
    with p.open("rb") as fh:
        d = pickle.load(fh)
    return {str(k): set(v) for k, v in d.items()}, p


def load_themes() -> tuple[dict[str, set], Path]:
    p = _pick_cache("portfolio_themes_*.pkl")
    if p is None:
        raise FileNotFoundError(
            f"未找到板块成分缓存（{CACHE_DIR}/portfolio_themes_*.pkl）")
    with p.open("rb") as fh:
        d = pickle.load(fh)
    return {str(k): set(v) for k, v in d.items()}, p


def load_news_by_day(days: list[str], news_dir: str) -> dict[str, set]:
    """逐日读政策题材（离线；`build_map` 传 news_dir 时只读该目录）。"""
    from engine.theme_pick import _canon
    from quant.news.theme_map import build_map

    out: dict[str, set] = {}
    n_rows = 0
    for d in days:
        try:
            m = build_map(d, news_dir=news_dir)
        except Exception as e:  # noqa: BLE001
            print(f"[disc] ⚠ {d} build_map 失败: {str(e)[:80]}", file=sys.stderr)
            continue
        n_rows += int(m.get("news_file_rows") or 0)
        ths = {_canon(t) for t in (m.get("themes") or {})}
        if ths:
            out[d] = ths
    print(f"[disc] 消息覆盖 {len(out)}/{len(days)} 日（共读 {n_rows} 条）",
          file=sys.stderr)
    return out


def resolve_policy_members(names: list[str], *, allow_network: bool) -> dict[str, set]:
    """把政策题材名解析为成分股（先读磁盘缓存，缺失时才联网）。"""
    from config.settings import MAIN_BOARD_PREFIX

    cache: dict[str, list[str]] = {}
    if POLICY_MEMBERS_CACHE.exists():
        try:
            cache = json.loads(POLICY_MEMBERS_CACHE.read_text(encoding="utf-8"))
        except Exception as e:  # noqa: BLE001
            print(f"[disc] ⚠ 成分缓存损坏（按空处理）：{type(e).__name__}",
                  file=sys.stderr)
            cache = {}

    missing = [n for n in names if n not in cache]
    if missing and allow_network:
        try:
            from datahub.rate_limit import get_pro
            from quant.limit_up.ths_index import find_ths_index, members_of
            pro = get_pro()
            for n in missing:
                hits = find_ths_index(pro, n)
                if not hits:
                    print(f"[disc]   题材「{n}」THS 未命中 → 记为未解析",
                          file=sys.stderr)
                    continue
                code = hits[0][0]
                ms = [c for c in members_of(pro, code)
                      if c.split(".")[0][:3] in MAIN_BOARD_PREFIX]
                if len(ms) < 10:
                    print(f"[disc]   题材「{n}」成分仅 {len(ms)} 只（<10）→ 跳过",
                          file=sys.stderr)
                    continue
                cache[n] = sorted(ms)
                print(f"[disc]   题材「{n}」→ {code} {len(ms)} 只成分",
                      file=sys.stderr)
            POLICY_MEMBERS_CACHE.parent.mkdir(parents=True, exist_ok=True)
            POLICY_MEMBERS_CACHE.write_text(
                json.dumps(cache, ensure_ascii=False, indent=2, sort_keys=True),
                encoding="utf-8")
        except Exception as e:  # noqa: BLE001
            print(f"[disc] ⚠ 联网解析成分失败（继续离线）："
                  f"{type(e).__name__}: {str(e)[:80]}", file=sys.stderr)
    elif missing:
        print(f"[disc] --no-network：{len(missing)} 个题材无成分缓存 "
              f"→ 记为未解析：{missing}", file=sys.stderr)

    return {n: set(cache[n]) for n in names if n in cache}


# ============================================================ 报告
def _pct(v) -> str:
    return "—" if v is None else f"{v * 100:.1f}%"


def _days(v) -> str:
    return "—" if v is None else f"{float(v):+.1f} 天"


def _bars(buckets: dict[str, int], total: int) -> str:
    colors = {BUCKET_OFF: "#3fb950", BUCKET_IGN: "#58a6ff",
              BUCKET_EARLY: "#d29922", BUCKET_LATE: "#f85149",
              BUCKET_UNKNOWN: "#6e7681"}
    rows = []
    for k in (BUCKET_OFF, BUCKET_IGN, BUCKET_EARLY, BUCKET_LATE,
              BUCKET_UNKNOWN):
        if k not in buckets:
            continue
        n = buckets[k]
        w = 0 if not total else max(1, round(n / total * 100))
        rows.append(
            f'<div style="display:flex;align-items:center;gap:10px;margin:7px 0">'
            f'<span style="width:78px;color:var(--fg2);font-size:12px">{k}</span>'
            f'<span style="flex:1;background:var(--bg3);border-radius:4px;'
            f'height:16px;overflow:hidden">'
            f'<span style="display:block;height:100%;width:{w}%;'
            f'background:{colors.get(k, "#8b949e")};opacity:.75"></span></span>'
            f'<span class="mono" style="width:76px;text-align:right">{n}'
            f'（{0 if not total else n / total * 100:.1f}%）</span></div>')
    return "".join(rows)


def render_html(res: dict, meta: dict, firsts: dict) -> str:
    from scripts.build_portfolio_report import CSS

    m1, m2, m3 = res["m1_exclusive_lead"], res["m2_lead_days"], res["m3_hit_stage"]
    nf, lf = firsts.get("nf") or {}, firsts.get("lf") or {}
    w = res["window"]
    d2 = m2["dist"]

    def card(k: str, v: str, d: str, cls: str = "") -> str:
        return (f'<div class="card"><div class="k">{k}</div>'
                f'<div class="v {cls}">{v}</div><div class="d">{d}</div></div>')

    # ① 表格
    rows1 = "".join(
        f'<tr><td class="mono">{t}</td>'
        f'<td class="mono">{nf.get(t, "—")}</td>'
        f'<td class="mono">{lf.get(t, "从未")}</td></tr>'
        for t in m1["news_first_earlier"])
    if not rows1:
        rows1 = '<tr><td colspan="3" style="color:var(--fg3)">无（消息未在量价之前发现任何题材）</td></tr>'

    # ② 逐题材
    rows2 = "".join(
        f'<tr><td class="mono">{r["theme"]}</td>'
        f'<td class="mono">{r["news_first"]}</td>'
        f'<td class="mono">{r["ladder_first"]}</td>'
        f'<td class="num" style="color:'
        f'{"var(--red)" if r["lead_days"] > 0 else ("var(--fg2)" if r["lead_days"] == 0 else "var(--green)")}">'
        f'{r["lead_days"]:+d}</td></tr>' for r in m2["per_theme"])
    if not rows2:
        rows2 = '<tr><td colspan="4" style="color:var(--fg3)">两路径无共同题材</td></tr>'

    rows3 = "".join(
        f'<tr><td class="mono">{r["theme"]}</td>'
        f'<td class="mono">{r["date"]}</td>'
        f'<td class="num">{r["up"]}</td>'
        f'<td>{r["bucket"]}</td></tr>' for r in m3["per_theme_first"])

    sens = res.get("sensitivity") or []
    rows_s = "".join(
        f'<tr><td class="num">≥ {s["min_up"]} 家</td>'
        f'<td class="num">{_pct(s["lead_ratio"])}</td>'
        f'<td class="num">{s["lead_n"]} / {s["lead_den"]}</td>'
        f'<td class="num">{s["ladder_never"]}</td>'
        f'<td class="num">{_days(s["median_lead_days"])}</td>'
        f'<td class="num">{s["n_both"]}</td></tr>' for s in sens)

    ratio = m1["ratio"] or 0.0
    if ratio >= 0.5:
        v1 = "消息在<b>过半数</b>的政策题材上先于量价出现。"
    elif ratio > 0:
        v1 = (f"消息只在 <b>{m1['numerator']}/{m1['denominator']}</b> 个政策题材上"
              f"先于量价出现 —— <b>不构成系统性领先优势</b>。")
    else:
        v1 = "消息在<b>任何</b>政策题材上都未先于量价出现。"
    if d2.get("n"):
        md = d2["median"]
        v2 = (f"两路径共同题材 {d2['n']} 个，中位<b>落后 {abs(md):.0f} 个交易日</b>"
              f"（量价更早），" if md < 0 else
              f"两路径共同题材 {d2['n']} 个，中位<b>领先 {md:.0f} 个交易日</b>，")
        v2 += f"其中领先 {d2['gt0']} / 落后 {d2['lt0']} 个。"
    else:
        v2 = "两路径无共同题材。"
    v3 = (f"消息命中的<b>当下</b>，{_pct(m3['lead_or_ignition_ratio'])}"
          f" 的题材仍处于「未启动或启动期」")
    if m3.get("n_first_hits"):
        fe_early = sum(v for k, v in (m3.get("first_hit_buckets") or {}).items()
                       if k in (BUCKET_OFF, BUCKET_IGN))
        v3 += (f"（按题材首次命中口径：{fe_early}/{m3['n_first_hits']} = "
               f"{fe_early / m3['n_first_hits'] * 100:.0f}%）")
    v3 += "。"

    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>消息驱动 · 题材发现指标 {w['start']}~{w['end']}</title>
<style>{CSS}</style></head><body><div class="wrap">
<header>
  <div class="kicker">P2-2 · 信息类指标（不参与选股排序）</div>
  <h1>消息驱动 —— 题材发现能力指标</h1>
  <div class="sub">窗口 {w['start']} ~ {w['end']}（{w['days']} 交易日）·
    对照口径：政策消息路径 vs 涨停量价路径</div>
  <div class="meta">
    <span><b>生成</b> {meta['generated_at']}</span>
    <span><b>消息源</b> {meta['news_dir']}</span>
    <span><b>涨停缓存</b> {meta['limits_cache']}</span>
    <span><b>板块缓存</b> {meta['themes_cache']}</span>
    <span><b>量价发现门槛</b> ≥ {meta['ladder_min']} 家涨停</span>
    <span><b>联网</b> {'是' if meta['network'] else '否'}</span>
  </div>
</header>

<div class="note warnc"><span class="t">⚠ 本报告是「发现能力」结论，不是收益证明</span>
  它只回答「政策消息是否比涨停量价<b>更早</b>把题材提出来」。<b>不得</b>据此宣称消息能提高收益
  —— 收益维度的 A/B 实测是 6 配置 Δ 4 正 2 负、无单调性（<b>无统计证据</b>）。
  若下表显示消息并不领先，正确结论就是「<b>消息未带来题材发现优势</b>」。</div>

<h2>一、结论速览 <span class="en">verdict</span></h2>
<div class="grid g3">
  {card("① 消息率先发现率", _pct(m1["ratio"]),
        f'{m1["numerator"]} / {m1["denominator"]} 个消息题材在量价之前出现'
        f'（其中 {m1["of_which_ladder_never"]} 个量价侧从未达标）')}
  {card("② 消息中位领先天数",
        _days(d2.get("median")) if d2.get("n") else "—",
        f'两路径共同题材 {m2["n_both"]} 个；'
        f'领先 {d2.get("gt0", 0)} / 持平 {d2.get("eq0", 0)} / '
        f'落后 {d2.get("lt0", 0)}（正=消息更快）')}
  {card("③ 消息命中时的早段率", _pct(m3["lead_or_ignition_ratio"]),
        f'{m3["lead_or_ignition_n"]} / {m3["n_known_events"]} 次消息命中时，'
        f'题材处于「未启动或启动期」')}
</div>
<div class="note hot"><span class="t">三句话结论（三者回答的是<b>不同</b>问题，不矛盾）</span>
<b>①② 「这个题材，量价是不是早就动过了？」</b> {v1} {v2}<br>
<b>③ 「消息落地的当下，题材是不是还在早段？」</b> {v3}
⇒ 合起来读：消息<b>不是</b>「发现器」（窗口内首次出现普遍晚于量价），
更像「<b>对已在池内题材的早段确认信号</b>」。唯一明确的独家先发现案例见 §二。</div>

<h2>二、① 消息独家率先发现 <span class="en">exclusive lead</span></h2>
<p class="lead">分母 = 消息路径确实提出过、且成分可评估的题材（{m1['denominator']} 个）。
分子 = 其中首次出现在<b>涨停达标日之前</b>的题材。</p>
<table><thead><tr><th>题材</th><th>消息首次出现</th><th>量价首次达标</th></tr></thead>
<tbody>{rows1}</tbody></table>
<div class="note">对照：量价侧率先出现的题材 <b>{m1['ladder_first_earlier_n']}</b> 个，
而消息侧率先 <b>{m1['numerator']}</b> 个。成分未能解析（无法评估）的消息题材
<b>{len(m1['unresolved_themes'])}</b> 个：{('、'.join(m1['unresolved_themes']) or '无')}。</div>

<h3>阈值敏感性 —— 口径一变结论就变，必须连着口径读</h3>
<p class="lead">「量价发现」的判据是「该题材当日涨停家数 ≥ N」。N=1 时，
<b>银行 / 证券 / 半导体</b> 这类大盘行业几乎每天都有 1 家涨停 ⇒ 量价「必然」更早发现，
指标退化成同义反复。故下表把 N 从 1 扫到 5。</p>
<table><thead><tr><th>涨停门槛</th><th class="num">消息率先率</th><th class="num">分子/分母</th>
<th class="num">量价从未达标</th><th class="num">中位天数差</th><th class="num">共同题材</th></tr></thead>
<tbody>{rows_s}</tbody></table>
<div class="note warnc"><b>读法：</b>「消息率先率」随 N 上升而上升、且「量价从未达标」同步上升，
说明消息的价值集中在 <b>不会出现涨停潮的窄题材</b>上 —— 这类题材量价路径<b>本来就发现不了</b>。
本报告正文采用 <b>N = {res['min_up']}</b>（对齐线上 <code>min_limit</code>）。</div>

<h2>三、② 两路径发现同一题材的天数差 <span class="en">lead days</span></h2>
<p class="lead">天数差 = 量价首次达标序号 − 消息首次出现序号。<b>正数 = 消息更快</b>；
负数 = 消息慢于量价（消息只是「跟着涨停跑」）。</p>
<div class="grid g4">
  {card("中位", _days(d2.get("median")) if d2.get("n") else "—", f'n={d2.get("n", 0)}')}
  {card("最小", f'{d2.get("min", 0):+d} 天' if d2.get("n") else "—", "最滞后的一例")}
  {card("最大", f'{d2.get("max", 0):+d} 天' if d2.get("n") else "—", "最领先的一例")}
  {card("领先 >0", f'{d2.get("gt0", 0)} 个', "消息确实更早")}
</div>
<table><thead><tr><th>题材</th><th>消息首次</th><th>量价首次达标</th><th class="num">天数差</th></tr></thead>
<tbody>{rows2}</tbody></table>

<h2>四、③ 消息命中日，题材所处阶段 <span class="en">stage at hit</span></h2>
<p class="lead">口径是 <code>quant/limit_up/stage.py</code> 的<b>降级代理</b>：离线缓存只有涨停名单（无最高板数据），
故用「当日涨停家数」近似 —— 未启动＝0 家、启动期＝1~2 家、发酵期＝3~5 家、中后期≥6 家。</p>
<div class="card"><div class="k">全部消息命中事件（{m3['n_known_events']} 次，另有 {m3['n_unknown_events']} 次成分未知）</div>
{_bars(m3["buckets"], m3["n_known_events"])}</div>
<div class="card" style="margin-top:14px"><div class="k">每题材<b>首次</b>命中（{m3['n_first_hits']} 个题材，避免反复命中放大样本）</div>
{_bars(m3["first_hit_buckets"], m3["n_first_hits"])}</div>
<table><thead><tr><th>题材</th><th>首次命中日</th><th class="num">当日涨停家数</th><th>桶别</th></tr></thead>
<tbody>{rows3}</tbody></table>

<h2>五、已知局限 <span class="en">limitations</span></h2>
<div class="note hot"><span class="t">必须与结论一起读</span>
<ul style="margin-left:18px">
<li><b>口径依赖严重</b>：「量价发现」的涨停门槛从 1 家改到 3 家，结论会显著变化（见 §二 敏感性表）。
    本报告默认 ≥3 家（对齐线上 <code>min_limit</code>）；<b>其他口径下的结论不得与本表混用</b>。</li>
<li><b>题材粒度不对等</b>：政策题材里「银行 / 证券 / 半导体 / 新能源汽车」是<b>宽行业</b>，
    与 40 个「热门概念」不是同一粒度 ⇒ 跨粒度比较天然偏向量价一侧。</li>
<li><b>这是发现能力指标，不是收益证明。</b>不得把它当作「消息能提高收益」的证据。</li>
<li><b>③ 是降级代理</b>：缺少「最高几板 / 真实炸板率」，与 <code>stage.classify</code> 的正式结论会有出入；
    代理口径只用于<b>分布观察</b>，不用于单点判定。</li>
<li><b>同日前视</b>：③ 用的是<b>当日</b>收盘后的涨停家数。若消息在盘前已发布，这一口径近似
    「当日反应」；若消息在盘后，则应视为「次日反应」。逐条消息的发布时刻未纳入。</li>
<li><b>回补通道 ≠ 实盘通道</b>：<code>major_news</code> 是通讯口径，条数与实盘 flash 不同 ⇒ 
    消息首次出现日<b>可能偏晚</b>（对本指标是<b>不利</b>方向，即真实领先幅度可能被低估）。</li>
<li><b>成分股前视偏差</b>：<code>ths_member</code> 用当前成分套历史。</li>
<li><b>未解析题材被排除在 ①② 之外</b>（只计入 ③ 的「成分未知」桶），会低估消息覆盖面。</li>
<li><b>策略冻结期</b>：本指标为信息类，不参与选股排序（旧版 README §18）。</li>
</ul></div>

<footer>
  <span>quant-dragon · P2-2 消息题材发现指标 · 生成于 {meta['generated_at']}</span>
  <span>本报告为研究用途，<b>不构成投资建议</b></span>
</footer>
</div></body></html>"""


# ============================================================ 主流程
def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(
        description="P2-2 消息驱动的题材发现指标（信息类，不参与选股排序）")
    ap.add_argument("--start", default=None, help="窗口起始 YYYYMMDD")
    ap.add_argument("--end", default=None, help="窗口结束 YYYYMMDD")
    ap.add_argument("--news-dir", default=None,
                    help="消息目录（默认 data/news/backfill）")
    ap.add_argument("--ladder-min", type=int, default=3,
                    help="量价侧「发现」的涨停家数门槛（默认 3，对齐线上 min_limit；"
                         "另有 1/2/3/5 的敏感性表）")
    ap.add_argument("--no-network", action="store_true",
                    help="禁止联网解析题材成分（缺失的记为未解析）")
    ap.add_argument("--out", default=None, help="指标 JSON 输出路径")
    ap.add_argument("--no-report", action="store_true", help="不渲染 HTML 报告")
    ap.add_argument("--report", default=None, help="HTML 报告输出路径")
    args = ap.parse_args()

    news_dir = args.news_dir or str(DATA_DIR / "news" / "backfill")
    limits, lim_p = load_limits()
    themes, th_p = load_themes()
    all_days = sorted(limits)
    if not all_days:
        print("[disc] ✗ 涨停缓存为空", file=sys.stderr)
        return 2

    start = (args.start or all_days[0]).replace("-", "")
    end = (args.end or all_days[-1]).replace("-", "")
    days = [d for d in all_days if start <= d <= end]
    if len(days) < 20:
        print(f"[disc] ✗ 窗口内仅 {len(days)} 个交易日（缓存覆盖 "
              f"{all_days[0]}~{all_days[-1]}）", file=sys.stderr)
        return 2
    print(f"[disc] 窗口 {days[0]} ~ {days[-1]}（{len(days)} 交易日）",
          file=sys.stderr)

    news_by_day = load_news_by_day(days, news_dir)
    if not news_by_day:
        print("[disc] ✗ 窗口内没有任何政策题材 —— 请检查消息目录 / 先跑 backfill",
              file=sys.stderr)
        return 2

    # 题材宇宙：40 板块 ∪ 消息题材（消息题材里缺成分的，联网补一次）
    news_all = sorted({t for s in news_by_day.values() for t in s})
    unresolved_names = sorted(set(news_all) - set(themes))
    members_by_theme = dict(themes)
    if unresolved_names:
        extra = resolve_policy_members(unresolved_names,
                                       allow_network=not args.no_network)
        members_by_theme.update(extra)
        print(f"[disc] 政策题材成分：待解析 {len(unresolved_names)} 个，"
              f"成功 {len(extra)} 个", file=sys.stderr)

    res = compute_metrics(days, news_by_day, members_by_theme, limits,
                          min_up=args.ladder_min)

    # ★ 阈值敏感性：`min_up=1` 对大盘行业（银行/证券）几乎没有区分度，
    #   会把「量价更早」变成同义反复 ⇒ 必须把敏感性一起报告（纪律 12 同源精神）。
    thresholds = sorted({1, 2, 3, 5, int(args.ladder_min)})
    sens = []
    for k in thresholds:
        r = compute_metrics(days, news_by_day, members_by_theme, limits, min_up=k)
        sens.append({
            "min_up": k,
            "lead_ratio": r["m1_exclusive_lead"]["ratio"],
            "lead_n": r["m1_exclusive_lead"]["numerator"],
            "lead_den": r["m1_exclusive_lead"]["denominator"],
            "median_lead_days": r["m2_lead_days"]["dist"].get("median"),
            "n_both": r["m2_lead_days"]["n_both"],
            "ladder_never": r["m1_exclusive_lead"]["of_which_ladder_never"],
        })
    res["sensitivity"] = sens
    print("[disc] 阈值敏感性（min_up → 消息率先率 / 中位天数差）：", file=sys.stderr)
    for s in sens:
        print(f"[disc]   ≥{s['min_up']} 家 → {_pct(s['lead_ratio'])}"
              f"（{s['lead_n']}/{s['lead_den']}，量价从未达标 {s['ladder_never']}）"
              f"  中位 {s['median_lead_days']}", file=sys.stderr)

    meta = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "news_dir": str(news_dir).replace("\\", "/"),
        "limits_cache": lim_p.name,
        "themes_cache": th_p.name,
        "network": not args.no_network,
        "ladder_min": args.ladder_min,
    }
    res["_meta"] = meta
    res["limitations"] = [
        "发现能力指标，不是收益证明；不得据此宣称消息能提高收益",
        "结论强依赖「量价发现」的涨停门槛（1/2/3/5 敏感性见 sensitivity）",
        "题材粒度不对等：政策题材含银行/证券等宽行业，与热门概念非同一粒度",
        "③ 是 stage 的降级代理（离线缓存无最高板数据），只用于分布观察",
        "③ 用当日收盘后的涨停家数；消息发布时刻未纳入（盘前/盘后混同）",
        "回补通道(major_news) 条数低于实盘 flash ⇒ 消息首次出现日可能偏晚",
        "成分股前视偏差（ths_member 用当前成分套历史）",
        "成分未解析的消息题材被排除在 ①② 之外",
        "策略冻结期内的信息类指标：不参与选股排序（旧版 README §18）",
    ]

    out = Path(args.out) if args.out else (
        DATA_DIR / "backtest" / f"news_discovery_metrics_{start}_{end}.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    from datahub.freeze import frozen_write_json
    st, det = frozen_write_json(out, res, label="news-discovery-metrics")
    print(f"[disc] → {out}（freeze {st}）", file=sys.stderr)

    m1, m2, m3 = res["m1_exclusive_lead"], res["m2_lead_days"], res["m3_hit_stage"]
    print("\n" + "=" * 78)
    print(f"消息驱动 · 题材发现指标   {days[0]} ~ {days[-1]}（{len(days)} 交易日）")
    print("-" * 78)
    print(f"  量价发现门槛 ≥{res['min_up']} 家涨停；"
          f"可评估题材 {res['universe']['evaluable_themes']} 个 / "
          f"消息题材 {res['universe']['news_themes']} 个"
          f"（未解析 {len(m1['unresolved_themes'])}）")
    print(f"  ① 消息率先发现 : {m1['numerator']}/{m1['denominator']} = "
          f"{_pct(m1['ratio'])}   （量价率先 {m1['ladder_first_earlier_n']} 个）")
    d = m2["dist"]
    if d.get("n"):
        print(f"  ② 天数差(消息领先) : 中位 {d['median']:+.1f} / 均 {d['mean']:+.1f} / "
              f"范围 [{d['min']:+d}, {d['max']:+d}]  "
              f"领先{d['gt0']} 持平{d['eq0']} 落后{d['lt0']}")
    print(f"  ③ 早段命中率   : {m3['lead_or_ignition_n']}/{m3['n_known_events']} = "
          f"{_pct(m3['lead_or_ignition_ratio'])}   桶别 {m3['buckets']}")
    print("=" * 78)

    if not args.no_report:
        html = render_html(res, meta,
                           first_days(res, days, news_by_day, members_by_theme,
                                      limits, min_up=args.ladder_min))
        rp = Path(args.report) if args.report else (
            OUT_DIR / f"news-discovery-{days[-1]}.html")
        rp.parent.mkdir(parents=True, exist_ok=True)
        rp.write_text(html, encoding="utf-8")
        print(f"[disc] 报告 → {rp}", file=sys.stderr)
    return 0


def first_days(res: dict, days, news_by_day, members_by_theme,
               limits_by_day, min_up: int = 3) -> dict:
    """渲染层需要的「首次出现日」明细（从磁盘数据现算，不读私有键）。

    ★ 刻意**不**把结果塞回 `res`：JSON 产物必须保持干净（不含渲染辅助字段），
      否则每次改渲染逻辑都会让「内容指纹」变化、造成无意义的 `overwritten`。
    """
    ev = set(members_by_theme)
    news_sets = {d: (news_by_day.get(d) or set()) for d in days}
    ladder = ladder_up_counts(days, limits_by_day, members_by_theme, min_up=min_up)
    ladder_sets = {d: set(v.keys()) for d, v in ladder.items()}
    return {"nf": first_seen(days, news_sets, ev),
            "lf": first_seen(days, ladder_sets, ev)}


if __name__ == "__main__":
    sys.exit(main())
