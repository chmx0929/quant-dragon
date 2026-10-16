#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""统一选股入口 —— **每次运行 = 一套完整的、基于当时最新舆情与数据的选股推荐**。

（2026-10-13 用户指示：「把纪律都去掉，我不要盘前推荐+盘中预览，而是每次运行都是
一套完整的基于最新舆情和数据的选股推荐」）

一、它替代了什么
----------------
此前是**双轨**：

  · 盘前（09:00 定时任务）：`theme_pick` + `build_playbook` —— 用**上一交易日收盘**数据；
  · 盘中：另开临时脚本（`live_today` / `nowcast_intraday`）—— 口径与回测不同源。

双轨的根因只有一个：**日频四源盘中都不发布**（`daily` / `limit_list_d` / `kpl_list` /
`ths_daily`），而题材阶段依赖 `ths_daily` 的新鲜度闸门 ⇒ 盘中跑主链路会 fail-closed
全剔、拿不到结论，于是被迫另开一条。现在由 `datahub/realtime.py` 的**实时叠加层**
把这个缺口补上（合成当日未完成 bar，官方数据一出自动退场）⇒ 主链路
**盘中/收盘跑的是同一份代码**，双轨没有必要，予以取消。

二、时点与数据模式（自动判定，无需人肉切换）
------------------------------------------
    时刻（上海，固定 UTC+8）        基准日 as_of        数据模式
    非交易日                        最近已完成交易日     官方（收盘）
    交易日 09:15 之前               上一交易日           官方
    交易日 09:15–16:30              今日                实时叠加（官方一出即退回）
    交易日 16:30 之后               今日                官方

三、题材发现 = 涨停梯队（最近一期） ∪ 最新舆情
--------------------------------------------
  · 梯队：读 `data/limit_up/ladder_<最近一期 ≤ as_of>.json`
          （盘中当日梯队尚未生成 ⇒ 自动回退到最近一期，并在产物里写明落后几天）
  · 舆情：读 `data/news/news_<最近一期 ≤ as_of>.jsonl`（盘中当日舆情已由 09:00 抓取）
  · 题材名展开为**全部标签**（一股可多题材），并逐个钉定到唯一 A 股同花顺指数
  ⇒ 顺序：**消息题材优先**（按强信号条数），再补梯队题材 —— 与 `theme_pick` 同序。

四、个股与买卖点：完全复用既有实现
--------------------------------
    stage.classify → candidate.screen / low_absorb.find_low_absorb → levels.plan
  ⇒ 与回测**同源**（这不是纪律，是算术：两份实现必然漂移）。

五、纪律（2026-10-13 用户明确取消门禁）
------------------------------------
用户已要求取消「纪律」作为**门禁/阻断**：不再因「已封存」「基准日未推进」「题材
未绑定」等条件拒绝出结果，而是**一律出结果 + 把该说的话写在产物里**。
保留的只有**事实性要求**（不是门禁）：
  · 数字一律**现算**，取不到就显示「—」，绝不回退旧数字；
  · 口径/时点/降级**如实标注**（`regime` 块、`unresolved_themes`、`caveats`）；
  · 不把「非回测口径的盘中合成 bar」说成回测口径。

用法
----
    E:/anaconda3/python.exe -m engine.pick                 # 自动时点，出完整推荐
    E:/anaconda3/python.exe -m engine.pick --date 20261013 # 指定基准日
    E:/anaconda3/python.exe -m engine.pick --no-overlay    # 关掉实时叠加（对照用）
    E:/anaconda3/python.exe -m engine.pick --print-only    # 只打印不落盘

产物
----
    reports/pick-<as_of>.html        自包含报告（本次运行）
    reports/pick-latest.html         同上，固定名（永远是最新一次运行）
    data/live/pick_<as_of>_<HHMM>.json   结构化结果（每次新文件，不覆盖）
    reports/theme_pick_<as_of>.json  既有口径产物（下游 build_playbook/settle/smoke 读它）
**stdout 额外打印一段 Markdown 表格**（可下单清单 + 挂单池 + 未通过 + 免责），
供定时任务推送**原样粘贴**（2026-10-13 用户指示「推送也按这个表格格式」）。
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config.settings import LIMIT_UP_DIR, NEWS_DIR, REPORT_DIR, DATA_DIR  # noqa: E402
from datahub import realtime  # noqa: E402
from engine.theme_pick import (  # noqa: E402
    _canon, expand_ladder_themes, run as pick_run,
)

LIVE_DIR = DATA_DIR / "live"
SHANGHAI = timezone(timedelta(hours=8))

#: 允许的题材数上限（消息题材 + 梯队题材合并后）
MAX_THEMES = 12

CAVEATS = [
    "本产物是**风险预算**，不是收益预测：买区/止损/止盈均由技术位 + ATR 算出，"
    "不构成「股价会到某价位」的判断。",
    "★ 盘中口径提示：计算所用的最后一根 K 线在盘中是**未完成 bar**（由实时行情合成）。"
    "回测与线上共用同一份几何代码，但回测用的是收盘 bar ⇒ 盘中价位与回测**不同源**。"
    "官方当日数据发布后，同一命令会自动切回官方口径。",
    "梯队标签取自**最近一期**梯队快照（盘中当日梯队尚未生成）；"
    "「今日新涨停」的票可能因此没有题材标签 —— 不代表没有题材。"
    "官方 `limit_list_d` 的 U 名单**不含 ST**，本入口推算涨停同样排除 ST。",
    "本系统不做「预测明天涨多少」。全部结论建立在「题材阶段 + 量价结构 + 风险预算」"
    "之上；题材名未能绑定到 A 股同花顺指数者，本次无板块数据可判，已在表内标注。",
    "本报告由程序自动生成，不构成投资建议；据此操作，风险自担。",
]


# ---------------------------------------------------------------- 时点 / 基准日


def resolve_context(now: datetime | None = None, pro=None) -> dict:
    """判定「现在该用哪个基准日、哪种数据模式」（纯 IO 壳，不含选股逻辑）。

    `pro` 可注入（便于离线断言交易日历相关分支，不必联网）。
    """
    import datahub.rate_limit as rl
    pro = pro if pro is not None else rl.get_pro()
    today = realtime.today_str(now)
    moment = realtime.market_moment(now)
    trading = realtime.is_trading_day(pro, today)
    prev = realtime.prev_trading_day(pro, today)

    if not trading:
        return {"as_of": prev, "regime": "non_trading", "trading_day": False,
                "moment": moment, "today": today, "overlay": False}
    if moment in realtime.OVERLAY_MOMENTS:
        return {"as_of": today, "regime": moment, "trading_day": True,
                "moment": moment, "today": today, "overlay": True}
    if moment == "closed":
        return {"as_of": today, "regime": moment, "trading_day": True,
                "moment": moment, "today": today, "overlay": False}
    # preopen
    return {"as_of": prev, "regime": moment, "trading_day": True,
            "moment": moment, "today": today, "overlay": False}


def latest_ladder_date(as_of: str) -> str:
    """`data/limit_up/` 中 ≤ as_of 的最近一期梯队日期（无则空串）。"""
    best = ""
    for p in sorted(LIMIT_UP_DIR.glob("ladder_*.json")):
        m = re.fullmatch(r"ladder_(\d{8})\.json", p.name)
        if m and m.group(1) <= str(as_of) and m.group(1) > best:
            best = m.group(1)
    return best


def latest_news_date(as_of: str) -> str:
    """`data/news/` 中 ≤ as_of 的最近一期舆情日期（兼容 8 位与 ISO 命名）。"""
    best = ""
    for p in sorted(NEWS_DIR.glob("news_*.jsonl")):
        m = re.fullmatch(r"news_(\d{8}|\d{4}-\d{2}-\d{2})\.jsonl", p.name)
        if not m:
            continue
        d = m.group(1).replace("-", "")
        if d <= str(as_of) and d > best:
            best = d
    return best


def _days_between(a: str, b: str) -> int:
    try:
        return (datetime.strptime(b, "%Y%m%d") - datetime.strptime(a, "%Y%m%d")).days
    except ValueError:
        return -1


# ---------------------------------------------------------------- 舆情新鲜度

def news_paths(date: str) -> list[Path]:
    """某日舆情文件的候选路径。★ **舆情文件名是 ISO**（`news_2026-10-14.jsonl`），
    但历史上也出现过 8 位命名 ⇒ 两种都认，避免「命名格式不同 ⇒ 误判缺失 ⇒ 重复抓取」。"""
    d = str(date)
    return [NEWS_DIR / f"news_{d[:4]}-{d[4:6]}-{d[6:]}.jsonl",
            NEWS_DIR / f"news_{d}.jsonl"]


def has_news(date: str) -> bool:
    """某日舆情是否已落盘。"""
    return any(p.exists() for p in news_paths(date))


def ensure_today_news(as_of: str, *, now: datetime | None = None,
                      fetch: bool = True) -> dict:
    """确保 `as_of` **当日**的舆情文件存在。只在 `as_of == 今天` 时才可能动手。

    ★ 为什么需要它（2026-10-14 实测暴露的真问题）：
      `resolve_themes()` 的注释假设「当日舆情是有的」，但**每日 09:00 的定时任务跑的是
      `--date <基准日>`**，而基准日 = 最近*完成*交易日 = **昨天** ⇒ **今天的舆情从来没被抓过**。
      于是盘中跑 `engine.pick`（as_of = 今天）时，`latest_news_date()` 会**静默回退到昨天**，
      而用户看到的字眼是「最新舆情」。⇒ 这里显式补齐，并把「补抓 / 仍缺失」的事实
      **一路带到产物（`news_fetch`）与推送正文**，不再静默。

    ⚠️ **不碰历史**：`as_of != today` ⇒ 直接返回、绝不抓取（历史回跑必须可复现）。
    ⚠️ 只补「当日」；**不改写任何已存在的舆情文件**（增量合并与冻结由 pipeline 负责）。
    """
    today = realtime.today_str(now)
    out = {"date": str(as_of), "today": today, "needed": False, "fetched": False,
           "ok": True, "mode": "skip", "detail": ""}
    if str(as_of) != today:
        out["detail"] = f"非当日（as_of={as_of} ≠ today={today}）⇒ 不抓取"
        return out
    if has_news(str(as_of)):
        out.update(mode="already", detail="当日舆情已就位")
        return out

    out["needed"] = True
    if not fetch:
        out.update(mode="disabled", ok=False,
                   detail="当日舆情缺失，但已禁用自动补抓（--no-fetch-news）")
        return out

    cmd = [sys.executable, "-m", "quant.news.pipeline",
           "--mode", "live", "--date", str(as_of)]
    try:
        r = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=900)
    except Exception as e:  # noqa: BLE001
        out.update(mode="error", ok=False,
                   detail=f"补抓异常 {type(e).__name__}: {str(e)[:80]}")
        return out
    if has_news(str(as_of)):
        out.update(mode="fetched", fetched=True, ok=True, detail="当日舆情已自动补抓")
    else:
        out.update(mode="failed", fetched=False, ok=False,
                   detail=f"补抓未产出文件（退出码 {r.returncode}）"
                          + (f"；stderr 尾：{r.stderr.strip()[-120:]}" if r.stderr else ""))
    return out


# ---------------------------------------------------------------- 题材发现


def read_ladders(date: str) -> list[dict]:
    p = LIMIT_UP_DIR / f"ladder_{date}.json"
    if not p.exists():
        return []
    try:
        return json.loads(p.read_text(encoding="utf-8")).get("ladders") or []
    except Exception:  # noqa: BLE001
        return []


def resolve_themes(as_of: str, *, ladder_top: int = 5, news_top: int = 5,
                   verify_news: bool = True) -> tuple[list[str], dict]:
    """解析本次要处理的题材清单（**消息优先，梯队补充**），并标注来源与确认路径。

    与 `engine.theme_pick.resolve_themes` 的差别只有一个：两个来源各自允许
    **不同的日期**（盘中当日梯队不存在，必须回退到最近一期；而当日舆情是有的）。
    排序、来源标注、强/弱信号分层规则与 `theme_pick` 完全一致。
    """
    from quant.news.theme_map import build_map as build_news_map
    from quant.news.theme_map import pinned_ts_code

    ld_date = latest_ladder_date(as_of)
    nw_date = latest_news_date(as_of)

    ld_themes = [_canon(t) for t in
                 expand_ladder_themes(read_ladders(ld_date), top=ladder_top,
                                      multi=True)] if ld_date else []
    _seen: set[str] = set()
    ld_themes = [t for t in ld_themes if not (t in _seen or _seen.add(t))]

    nm: dict = {}
    if nw_date:
        try:
            nm = build_news_map(nw_date, verify=verify_news)
        except Exception as e:  # noqa: BLE001
            print(f"[pick] ⚠ 舆情映射失败（{type(e).__name__}: {str(e)[:60]}）"
                  f"—— 本次仅用涨停梯队题材", file=sys.stderr)
            nm = {}
    news_lookup = {_canon(k): v for k, v in (nm.get("themes") or {}).items()}
    news_themes: list[str] = []
    for t in (_canon(x) for x in news_lookup):
        if t not in news_themes:
            news_themes.append(t)
    strong_themes = {_canon(t) for t in (nm.get("strong_themes") or [])}

    meta: dict[str, dict] = {}
    ordered: list[str] = []
    for t in news_themes[:news_top]:
        if t in ordered:
            continue
        ordered.append(t)
        d = news_lookup[t]
        meta[t] = {
            "source": "消息",
            "route": "消息-强信号" if t in strong_themes else "消息-弱信号",
            "news_count": d["count"], "news_strong": d["strong"],
            "news_max_score": d["max_score"],
            "news_labels": d["labels"], "news_tools": d["tools"],
            "news_by_label": {k: v for k, v in (d.get("by_label") or {}).items()},
            "samples": d.get("strong_samples") or d.get("samples") or [],
            "ths_code": d.get("ths_code", ""),
            "ths_verified": bool(d.get("ths_verified", False)),
        }
    for t in ld_themes:
        if t in meta:
            meta[t]["source"] = "消息+涨停梯队"
            continue
        meta[t] = {"source": "涨停梯队", "route": "涨停梯队",
                   "news_count": 0, "news_strong": 0,
                   "ths_code": pinned_ts_code(t), "ths_verified": False}
        if t not in ordered:
            ordered.append(t)

    diag = {
        "source": "both",
        "ladder_date": ld_date,
        "news_date": nw_date,
        "ladder_stale_days": _days_between(ld_date, as_of) if ld_date else -1,
        "news_stale_days": _days_between(nw_date, as_of) if nw_date else -1,
        "ladder_themes": ld_themes,
        "news_themes": news_themes,
        "news_strong_themes": sorted(strong_themes),
        "news_unresolved": nm.get("unresolved") or [],
        "news_verified": bool(verify_news),
        "news_rows": nm.get("news_file_rows", 0),
        "news_policy_positive": nm.get("policy_positive", 0),
        "news_matched_rows": nm.get("matched_rows", 0),
    }
    return ordered[:MAX_THEMES], {"by_theme": meta, **diag}


# ---------------------------------------------------------------- 挂单池与仓位


def _live_overview() -> dict:
    """用**实时推算**的涨停名单合成「当日情绪总览」（盘中没有 ladder 文件可用）。"""
    st = realtime.state()
    if not st:
        return {}
    from collections import Counter
    rows = [r for r in st.limit_rows() if r["limit"] == "U"]
    c = Counter(int(r["limit_times"]) for r in rows)
    return {"total_limit_up": len(rows),
            "max_boards": max(c) if c else 0,
            "board_distribution": {str(k): c[k] for k in sorted(c)},
            "source": "realtime_overlay"}


def ladder_stats_for(as_of: str) -> dict:
    """当日 / 前一交易日的涨停梯队概览。

    ★ 与 `build_playbook._ladder_stats(date)` 的差别：盘中**当日梯队文件尚未生成**，
      此时用实时推算的涨停名单合成 `today` 总览（并在产物里标注来源），
      否则环境闸门会因 `today={}` 而失去两条判据（静默偏向激进档）。
    """
    def _ov(p: Path) -> dict:
        try:
            return json.loads(p.read_text(encoding="utf-8")).get("overview") or {}
        except Exception:  # noqa: BLE001
            return {}

    today, src = {}, ""
    tp = LIMIT_UP_DIR / f"ladder_{as_of}.json"
    if tp.exists():
        today, src = _ov(tp), f"ladder_{as_of}"
    elif realtime.is_active():
        today, src = _live_overview(), "realtime"
    prevs = [p for p in sorted(LIMIT_UP_DIR.glob("ladder_*.json"))
             if re.fullmatch(r"ladder_(\d{8})\.json", p.name) and p.name[7:15] < str(as_of)]
    return {"today": today, "today_source": src,
            "prev": _ov(prevs[-1]) if prevs else {},
            "prev_date": prevs[-1].name[7:15] if prevs else ""}


def build_action(pick: dict, *, capital: float = 0.0, per_theme: int = 1) -> dict:
    """把推荐清单变成**可执行的挂单池 + 仓位**（复用 `build_playbook` 的实现）。

    ★ 口径沿用定稿值：`per_theme=1`（每题材 1 只）、候选宇宙 = **低吸路径**
      （回测 `build_plans` 的 `ok` 池只含未涨停放量股，「强势股/涨停身位」不在其中）
      ⇒ 故挂单池可能比「可下单推荐」短，两者都列出来，不互相冒充。
    ★ `capital=0`（默认）表示**不考虑本金**：只给价位、风险距离与目标权重，
      不算股数金额。要股数就传 `--capital 100000`。
    """
    from scripts.build_playbook import (build_orders, compute_budget, env_gate,
                                        _index_env, _next_trade_gap)
    res = pick.get("result") or {}
    if not res:
        return {"skipped": "no_result"}
    as_of = pick["as_of"]
    env = _index_env(as_of)
    gap = _next_trade_gap(as_of)
    lad = ladder_stats_for(as_of)
    gate = env_gate(env, lad, gap)
    orders = build_orders(res, env, capital, per_theme=per_theme, include_strong=False)
    budget = compute_budget(gate, orders, capital)
    return {
        "capital": capital, "per_theme": per_theme,
        "env": env, "gap": gap,
        "ladder_today_source": lad.get("today_source", ""),
        "ladder_prev_date": lad.get("prev_date", ""),
        "gate": {k: v for k, v in gate.items() if k != "env"},
        "orders": orders, "budget": budget,
    }


# ---------------------------------------------------------------- 主流程


def run(as_of: str | None = None, *, now: datetime | None = None,
        overlay: bool = True, ladder_top: int = 5, news_top: int = 5,
        top: int = 3, with_intraday: bool = False,
        capital: float = 0.0, per_theme: int = 1, pro=None,
        fetch_news: bool = True) -> dict:
    """跑一次完整选股。返回一份自包含的结果字典（含 `regime` 与 `result`）。"""
    ctx = resolve_context(now, pro=pro)
    if as_of:
        ctx = {**ctx, "as_of": str(as_of), "as_of_source": "用户指定",
               "overlay": ctx["overlay"] and str(as_of) == ctx["today"]}
    else:
        ctx["as_of_source"] = "自动判定"

    overlay_ok = False
    if overlay and ctx.get("overlay"):
        overlay_ok = realtime.enable(now=now)
    else:
        realtime.disable()

    as_of = ctx["as_of"]
    # ★ 顺序铁律：**必须先补齐当日舆情，再解析题材**。
    #   `resolve_themes()` 内部按 `latest_news_date(as_of)` 取文件，当日缺失会**静默回退上一期**
    #   （2026-10-14 实测踩坑：盘中推荐用着昨天的舆情，字面却写「最新舆情」）。
    news_fetch = ensure_today_news(as_of, now=now, fetch=fetch_news)
    if news_fetch["mode"] == "fetched":
        print(f"[pick] ✓ 当日舆情缺失 ⇒ 已自动补抓 {news_fetch['date']}"
              f"（未改动任何历史舆情文件）", file=sys.stderr)
    elif news_fetch["needed"] and not news_fetch["ok"]:
        print(f"[pick] ⚠ {news_fetch['detail']}", file=sys.stderr)
    themes, meta = resolve_themes(as_of, ladder_top=ladder_top, news_top=news_top)
    print(f"[pick] 基准日 {as_of}（{ctx.get('as_of_source', '?')}）· 时点 "
          f"{realtime.MOMENT_CN.get(ctx['regime'], ctx['regime'])}· 数据模式 "
          f"{'实时叠加' if overlay_ok else '官方'} · 题材 {len(themes)} 个",
          file=sys.stderr)

    result: dict = {}
    if themes:
        result = pick_run(as_of, themes, top_candidates=top, theme_meta=meta,
                          strong_relax=False, with_intraday=with_intraday)
    else:
        print("[pick] ⚠ 无可处理题材（梯队与舆情都没给出题材）—— 仍出报告，"
              "但推荐为空", file=sys.stderr)

    out = {
        "kind": "unified_pick", "schema": 1,
        "generated_at": datetime.now(SHANGHAI).isoformat(timespec="seconds"),
        "as_of": as_of,
        "as_of_source": ctx.get("as_of_source", "?"),
        "regime": {
            "moment": ctx["regime"],
            "moment_cn": realtime.MOMENT_CN.get(ctx["regime"], ctx["regime"]),
            "trading_day": ctx["trading_day"],
            "today": ctx["today"],
            "data_mode": "realtime_overlay" if overlay_ok else "official",
            "overlay_requested": bool(overlay),
            "realtime": realtime.info() if overlay_ok else {"enabled": False},
        },
        "news_fetch": news_fetch,
        "theme_meta": {k: v for k, v in meta.items() if k != "by_theme"},
        "themes": themes,
        "result": result,
        "caveats": CAVEATS,
    }
    try:
        out["action"] = build_action(out, capital=capital, per_theme=per_theme)
    except Exception as e:  # noqa: BLE001
        print(f"[pick] ⚠ 挂单池/仓位计算失败（{type(e).__name__}: {str(e)[:80]}）"
              f"—— 推荐清单不受影响", file=sys.stderr)
        out["action"] = {"error": f"{type(e).__name__}: {e}"}
    return out


def _fmt_theme_rows(pick: dict) -> list[dict]:
    """题材层视图（现算，不读旧产物）。"""
    res = pick.get("result") or {}
    tmeta = (pick.get("theme_meta") or {}).get("by_theme") or {}
    rows = []
    for th in (pick.get("themes") or []):
        b = (res.get("themes") or {}).get(th) or {}
        m = b.get("metrics") or {}
        tm = tmeta.get(th) or {}
        rows.append({
            "theme": th,
            "source": b.get("theme_source") or tm.get("source", "?"),
            "route": b.get("confirm_route") or tm.get("route", "?"),
            "stage": b.get("stage_cn") or "—",
            "buy_allowed": bool(b.get("buy_allowed")),
            "limit_count": m.get("limit_count", 0),
            "max_boards": m.get("max_boards", 0),
            "vol_ratio": m.get("vol_ratio_5v20", 0),
            "ths_code": b.get("ths_code") or (res.get("theme_index") or {})
            .get(th, {}).get("ths_code", ""),
            "ths_binding": b.get("ths_binding") or "",
            "binding_failed": bool(b.get("binding_failed")),
            "news_count": b.get("news_count", tm.get("news_count", 0)),
            "news_strong": b.get("news_strong", tm.get("news_strong", 0)),
            "note": b.get("note", ""),
            "evidence": b.get("evidence") or [],
        })
    return rows


def brief(pick: dict) -> str:
    res = pick.get("result") or {}
    rg = pick["regime"]
    L = ["", "=" * 76,
         f"统一选股推荐   基准日 {pick['as_of']}   时点 {rg['moment_cn']}"
         f"   数据模式 {'实时叠加' if rg['data_mode'] == 'realtime_overlay' else '官方'}",
         "=" * 76]
    rt = rg.get("realtime") or {}
    if rt.get("enabled"):
        L.append(f"· 实时快照：{rt.get('n_quotes')}/{rt.get('n_universe')} 只，"
                 f"行情时间 {rt.get('quote_ts') or '—'}（上一交易日 {rt.get('prev_date')}）")
    else:
        L.append("· 数据口径：官方收盘数据（叠加层未启用）")
    tm = pick.get("theme_meta") or {}
    if tm:
        L.append(f"· 题材来源：梯队 {tm.get('ladder_date') or '—'}"
                 f"（落后 {tm.get('ladder_stale_days')} 天） ∪ 舆情 "
                 f"{tm.get('news_date') or '—'}（落后 {tm.get('news_stale_days')} 天）"
                 f"；舆情命中 {tm.get('news_matched_rows', 0)} 行 / "
                 f"政策正面 {tm.get('news_policy_positive', 0)} 条")
    for r in _fmt_theme_rows(pick):
        flag = "可买" if r["buy_allowed"] else "不可买"
        L.append(f"\n【{r['theme']}】{r['stage']}  {flag}  "
                 f"涨停{r['limit_count']}家/最高{r['max_boards']}板/量比{r['vol_ratio']}  "
                 f"⟨{r['source']} / {r['route']}⟩ 指数:{r['ths_code'] or '未绑定'}")
        if r["note"]:
            L.append(f"   ⚠ {r['note']}")
        if r["binding_failed"]:
            L.append(f"   ⚠ 题材名未绑定 A 股同花顺指数（{r['ths_binding']}）"
                     f"⇒ 本次无板块数据可判")

    buy = res.get("buy_recommendations") or []
    L.append(f"\n{'—' * 76}")
    L.append(f"★ 可下单推荐 {len(buy)} 只：")
    if not buy:
        L.append("  （无）—— 这本身是有效结论：题材阶段或风险预算不满足。")
    for it in buy:
        L.append(f"  {it['name']}({it['ts_code']})  【{it['theme']}】{it['theme_stage']}"
                 f"  现价 {it['last_close']}")
        L.append(f"      买区 {it['buy_low']}~{it['buy_high']}  止损 {it['stop_loss']}"
                 f"  止盈 {it['take_profit_1']}  风险 {it['metrics'].get('risk_pct')}%"
                 f"  止盈距离 {it['metrics'].get('reward_pct')}%")
        L.append(f"      路径 {it['route']}  ·  {it['verdict']}")
    watch = res.get("watch_only") or []
    L.append(f"\n★ 观望（不可下单 / 阶段不符）{len(watch)} 条 —— 明细见 HTML。")

    act = pick.get("action") or {}
    if act.get("orders"):
        g, o, b = act["gate"], act["orders"], act["budget"]
        tier_cn = {"attack": "进攻", "neutral": "中性", "defend": "防守"}.get(g["tier"], "?")
        L.append(f"\n★ 挂单池（定稿口径：每题材 {act['per_theme']} 只 · 低吸路径 · "
                 f"环境档位 {tier_cn}；最多并发 {g['max_pos']} 笔 / 总仓位上限 "
                 f"{g['cap_pct']:.0f}%）  当日梯队来源 {act.get('ladder_today_source') or '—'}")
        if not o["rows"]:
            L.append("  （空）—— 低吸路径本日无候选（强势股/涨停身位不在回测宇宙内，"
                     "故不进挂单池）。")
        for r in o["rows"]:
            L.append(f"  {r['name']}({r['ts_code']})  挂单 {r['buy_high']}  "
                     f"止损 {r['stop_loss']}  止盈 {r['take_profit_1']}  "
                     f"目标权重 {r['w_target_pct']}%  止损距离 {r['risk_pct']}%"
                     + (f"  股数 {r['shares']}" if r.get("shares") else ""))
        L.append(f"  清单 {b['n_candidates']} 只 → 截断后 {b['keep_n']} 只"
                 f"（超并发上限放弃 {b['drop_n']} 只）；"
                 f"目标权重合计 {b['keep_target_w_pct']}% / 上限 {b['cap_pct']:.0f}%")
    elif act.get("skipped"):
        L.append(f"\n★ 挂单池：未生成（{act['skipped']}）")
    elif act.get("error"):
        L.append(f"\n★ 挂单池：计算失败（{act['error']}）")

    un = res.get("unresolved_themes") or []
    if un:
        L.append(f"\n★ 题材名未绑定 A 股指数 {len(un)} 个（本次无板块数据可判）：")
        for u in un:
            L.append(f"  · {u['theme']}：{u['reason']}")
    L.append(f"\n{'—' * 76}")
    for c in CAVEATS:
        L.append(f"· {c}")
    return "\n".join(L)


# ---------------------------------------------------------------- 推送表格（Markdown）
#
# ★ 2026-10-13 用户指示：「以后每次定时任务的推送也按这个表格格式推送吧」
#   ⇒ 表格**由代码生成**、不靠人复述：定时任务把本函数输出**原样粘贴**即可，
#     格式不会随每次汇报的口头描述漂移。列名与顺序是**对外约定**，
#     改它们等于改推送格式 ⇒ 已由 `selftest._pick_checks()` 锁死。

# ★ 2026-10-16 用户指示：推送表格统一为下方 10 列样式（加序号与「在买区?」，
#   数值统一 2 位小数；标的写作「名称 (代码)」）——**包括 9:00 定时任务的推送**。
MD_COLS = ("#", "标的", "题材·阶段", "现价", "买区", "止损", "止盈",
           "止损距离", "路径", "在买区?")
MD_ORDER_COLS = ("标的", "题材", "挂单价", "止损", "止盈", "目标权重", "止损距离")

# ---- 「在买区?」展示判定（2026-10-16 新增；**只影响推送展示、不进任何交易口径**）----
#: 上沿容差：现价 ≤ 上沿×1.005 仍算「容差内」（沿用 live_today 时代的既有容差口径）。
ZONE_TOL_HIGH = 1.005
#: 「贴容差界」追加缓冲：刚超出容差界（≤0.1%）记「贴容差界」（本轮新增的展示缓冲）。
ZONE_TOL_EDGE = 1.001


def _f2(x) -> str:
    """数值 → 2 位小数字符串；取不到 → 「—」（纪律：取不到写「—」，不静默回退）。"""
    try:
        return f"{float(x):.2f}"
    except (TypeError, ValueError):
        return "—"


def _pct(x) -> str:
    """百分比（数值）→ 2 位小数 + %；取不到 → 「—」。"""
    if x is None:
        return "—"
    try:
        return f"{float(x):.2f}%"
    except (TypeError, ValueError):
        return "—"


def _zone_state(px, lo, hi) -> str:
    """现价相对买区 [lo, hi] 的展示状态（推送表格「在买区?」列）。

    五档（价格自低到高）：低于下沿 / ✅ 在买区 / 容差内 ✅ / 贴容差界 / 高于上沿。
    ★ 仅展示用：不参与任何买卖闸门（阶段/风险预算照旧在上游判定）。
    """
    if px is None or lo is None or hi is None:
        return "—"
    px, lo, hi = float(px), float(lo), float(hi)
    if px < lo:
        return "低于下沿"
    if px <= hi:
        return "✅ 在买区"
    if px <= hi * ZONE_TOL_HIGH:
        return "容差内 ✅"
    if px <= hi * ZONE_TOL_HIGH * ZONE_TOL_EDGE:
        return "贴容差界"
    return "高于上沿"

#: 免责声明（**原文照抄**，不得改写）。写在表格内 ⇒ 只要推送带表格就必然带上它。
DISCLAIMER = ("回测绝对收益含成分股前视偏差（题材当前成分中约 2.5% 的股票在回测起点后"
              "才上市，构成可证明的前视偏差下界），不可当作实盘预期；可信的是规程本身"
              "（价位怎么定、止损放哪、买多少、什么情况不买）。本内容不构成投资建议。")


def _md(cells: list) -> str:
    """一行 Markdown 表格。★ 单元格内的 `|` 必须转义，否则会**多出一列**、
    整个表格在渲染端塌掉（这是 Markdown 表格最常见的静默坏法）。"""
    return "| " + " | ".join(str(c).replace("|", "\\|") for c in cells) + " |"


def _md_table(cols: tuple, rows: list[list]) -> list[str]:
    out = [_md(list(cols)), _md(["---"] * len(cols))]
    out += [_md(r) for r in rows]
    return out


def md_tables(pick: dict) -> str:
    """把结论渲染成**可直接粘贴推送的 Markdown 表格**（定时任务推送口径）。

    结构固定三块 + 免责：可下单推荐表 / 挂单池表 / 未通过统计 / 已知局限。
    空结果**不输出残缺表格**，而是明确写「（无）」—— 空清单本身是有效结论。
    """
    res = pick.get("result") or {}
    rg = pick["regime"]
    rt = rg.get("realtime") or {}
    overlay = rg["data_mode"] == "realtime_overlay"
    buy = res.get("buy_recommendations") or []
    watch = res.get("watch_only") or []
    act = pick.get("action") or {}
    tm = pick.get("theme_meta") or {}

    L: list[str] = []
    mode = (f"实时叠加（快照 {rt.get('n_quotes')}/{rt.get('n_universe')}，"
            f"行情时间 {rt.get('quote_ts') or '—'}）" if overlay else "官方收盘")
    L.append(f"**统一选股推荐** 基准日 {pick['as_of']} · 时点 {rg['moment_cn']} · "
             f"数据模式 {mode}")
    L.append(f"题材来源：梯队 {tm.get('ladder_date') or '—'}"
             f"（落后 {tm.get('ladder_stale_days')} 天） ∪ 舆情 "
             f"{tm.get('news_date') or '—'}（落后 {tm.get('news_stale_days')} 天）")
    # ★ 舆情落后于基准日 ⇒ **必须显眼告警**：「最新舆情」不是自动来的 ——
    #   engine.pick 只读已落盘文件，当日没抓过就会用上一期（2026-10-14 实测踩坑）。
    _nsd = tm.get("news_stale_days")
    if isinstance(_nsd, int) and _nsd > 0:
        _nf = pick.get("news_fetch") or {}
        _why = {"failed": "已尝试自动补抓但未成功",
                "disabled": "已禁用自动补抓（--no-fetch-news）",
                "error": "自动补抓异常"}.get(
                    _nf.get("mode"), "该期舆情未被抓取")
        L.append(f"> ⚠ **本次舆情落后 {_nsd} 天**（{_why}）⇒ 题材发现用的是**上一期**舆情、"
                 f"不是当日。要当日舆情请先跑 "
                 f"`python -m quant.news.pipeline --mode live --date {pick['as_of']}`。")
    L.append("")

    L.append(f"**一、可下单推荐（{len(buy)} 只）** —— 题材阶段 ✔ + 风险预算 ✔")
    L.append("")
    if buy:
        rows = []
        for _i, it in enumerate(buy, 1):
            m = it.get("metrics") or {}
            rows.append([
                _i,
                f"{it['name']} ({it['ts_code']})",
                f"{it['theme']}·{it['theme_stage']}",
                _f2(it["last_close"]),
                f"{_f2(it['buy_low'])}~{_f2(it['buy_high'])}",
                _f2(it["stop_loss"]), _f2(it["take_profit_1"]),
                _pct(m.get("risk_pct")),
                "低吸" if str(it.get("route", "")).startswith("低吸") else "强势股",
                _zone_state(it["last_close"], it["buy_low"], it["buy_high"]),
            ])
        L += _md_table(MD_COLS, rows)
    else:
        L.append("（无）—— 题材阶段或风险预算不满足；空清单本身是有效结论。")
    L.append("")

    pr = act.get("per_theme")
    if act.get("orders") and pr is not None:
        g = act["gate"]
        o = act["orders"]
        b = act["budget"]
        tier_cn = {"attack": "进攻", "neutral": "中性",
                   "defend": "防守"}.get(g.get("tier"), "?")
        L.append(f"**二、挂单池（定稿口径：每题材 {pr} 只 · 低吸路径 · 环境档位 {tier_cn}，"
                 f"上限 {g.get('max_pos')} 笔 / {g.get('cap_pct'):.0f}%）**")
        L.append("")
        if o.get("rows"):
            rows = [[f"{r['name']} ({r['ts_code']})", r["theme"], r["buy_high"],
                     r["stop_loss"], r["take_profit_1"],
                     f"{r['w_target_pct']}%", f"{r['risk_pct']}%"]
                    for r in o["rows"]]
            L += _md_table(MD_ORDER_COLS, rows)
            L.append("")
            L.append(f"清单 {b['n_candidates']} 只 → 按止损距离升序截断至 "
                     f"**{b['keep_n']}** 只（超并发上限放弃 {b['drop_n']} 只）；"
                     f"目标权重合计 **{b['keep_target_w_pct']}%** / 上限 "
                     f"{b['cap_pct']:.0f}%"
                     + ("。" if b.get("capital_considered")
                        else "（默认不考虑本金：只给价位与目标权重，加 `--capital N` 出股数）。"))
        else:
            L.append("（空）—— 低吸路径本日无候选；「强势股/涨停身位」不在回测宇宙内，"
                     "故不进挂单池（见上表可下单清单）。")
        L.append("")

    un = res.get("unresolved_themes") or []
    L.append(f"**未通过**：题材阶段不符或不满足风险预算 {len(watch)} 条（明细见报告）；"
             + (f"题材名未绑定 A 股同花顺指数 {len(un)} 个："
                f"{'、'.join(u['theme'] for u in un)}。" if un else "题材名全部绑定成功。"))
    if watch:
        L.append("")
        L.append("_未通过清单（题材 · 阶段 · 原因）_")
        L.append("")
        # ★ 未绑定 A 股指数的题材，其 `theme_stage` 为空 ⇒ 上游模板会渲染成
        #   「板块处于「」」这种坏文案（阶段是空串）。这里在**渲染层**改写，
        #   不动 theme_pick 的口径（纪律：不得为「更好看」改上游判据）。
        un_names = {u.get("theme") for u in un if u.get("theme")}
        rows = []
        for it in watch[:20]:
            th = it.get("theme") or "—"
            st = it.get("theme_stage") or ""
            rs = it.get("reason") or it.get("verdict") or ""
            if not st and th in un_names:
                st = "—"
                rs = "题材名未绑定 A 股同花顺指数，未能判定阶段 ⇒ 不参与选股"
            rows.append([th, st or "—", it.get("name") or "—", rs[:40]])
        L += _md_table(("题材", "阶段", "标的", "原因"), rows)
        if len(watch) > 20:
            L.append(f"… 其余 {len(watch) - 20} 条见报告。")
    L.append("")
    L.append(f"**已知局限**：{'；'.join(CAVEATS[:2])}")
    L.append("")
    L.append(f"> {DISCLAIMER}")
    return "\n".join(L)


# ---------------------------------------------------------------- HTML 报告

CSS = """
:root{--bg:#0f1216;--fg:#e8edf3;--mut:#9aa7b4;--line:#26303c;--card:#171d24;
--ok:#3ddc97;--warn:#ffb454;--bad:#ff6b6b;--accent:#5aa9ff;}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);
font:14px/1.65 "Segoe UI","Microsoft YaHei",system-ui,sans-serif}
.wrap{max-width:1180px;margin:0 auto;padding:26px 20px 60px}
h1{font-size:22px;margin:0 0 4px}
h2{font-size:16px;margin:30px 0 10px;padding-left:9px;border-left:3px solid var(--accent)}
.sub{color:var(--mut);font-size:13px;margin-bottom:18px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:12px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:13px 15px}
.k{color:var(--mut);font-size:12px;letter-spacing:.4px}
.v{font-size:20px;font-weight:600;margin:3px 0 2px}
.d{color:var(--mut);font-size:12px;line-height:1.5}
table{width:100%;border-collapse:collapse;background:var(--card);
border:1px solid var(--line);border-radius:10px;overflow:hidden}
th,td{padding:8px 10px;text-align:right;border-bottom:1px solid var(--line);font-size:13px}
th{background:#1d252e;color:var(--mut);font-weight:600;font-size:12px}
th:first-child,td:first-child{text-align:left}
tr:last-child td{border-bottom:none}
.pill{display:inline-block;padding:1px 8px;border-radius:999px;font-size:12px;
border:1px solid var(--line)}
.ok{color:var(--ok)}.bad{color:var(--bad)}.warn{color:var(--warn)}
.mut{color:var(--mut)}
.note{background:var(--card);border:1px solid var(--line);border-left:3px solid var(--warn);
border-radius:8px;padding:11px 14px;margin:10px 0;font-size:13px;color:var(--mut)}
.note b{color:var(--fg)}
.foot{margin-top:34px;padding-top:14px;border-top:1px solid var(--line);
color:var(--mut);font-size:12px}
code{background:#1d252e;padding:1px 5px;border-radius:4px;font-size:12px}
"""


def _esc(x) -> str:
    return (str(x if x is not None else "—")
            .replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def render(pick: dict) -> str:
    res = pick.get("result") or {}
    rg = pick["regime"]
    rt = rg.get("realtime") or {}
    trows = _fmt_theme_rows(pick)
    buy = res.get("buy_recommendations") or []
    watch = res.get("watch_only") or []
    tm = pick.get("theme_meta") or {}
    overlay = rg["data_mode"] == "realtime_overlay"

    cards = "".join(
        f'<div class="card"><div class="k">{_esc(k)}</div>'
        f'<div class="v">{_esc(v)}</div><div class="d">{_esc(d)}</div></div>'
        for k, v, d in [
            ("基准日", pick["as_of"], f'时点：{rg["moment_cn"]}'
             f'（{pick.get("as_of_source", "?")}）'),
            ("数据模式", "实时叠加" if overlay else "官方收盘",
             (f'快照 {rt.get("n_quotes")}/{rt.get("n_universe")} 只，'
              f'行情时间 {rt.get("quote_ts") or "—"}' if overlay
              else "官方日频数据可用，未使用合成 bar")),
            ("可下单标的", f'{len(buy)} 只',
             f'过「题材阶段 + 风险预算」双闸门；观望 {len(watch)} 条'),
            ("题材", f'{len(trows)} 个',
             f'梯队 {tm.get("ladder_date") or "—"} ∪ 舆情 {tm.get("news_date") or "—"}'),
        ])

    def _trow(r: dict) -> str:
        cls = "ok" if r["buy_allowed"] else "mut"
        return (f'<tr><td>{_esc(r["theme"])}'
                f'{" <span class=\"pill bad\">未绑定指数</span>" if r["binding_failed"] else ""}'
                f'</td><td>{_esc(r["source"])}</td><td>{_esc(r["route"])}</td>'
                f'<td class="{cls}">{_esc(r["stage"])}</td>'
                f'<td>{"是" if r["buy_allowed"] else "否"}</td>'
                f'<td>{_esc(r["limit_count"])}</td><td>{_esc(r["max_boards"])}</td>'
                f'<td>{_esc(r["vol_ratio"])}</td>'
                f'<td>{_esc(r["ths_code"] or "—")}</td>'
                f'<td>{_esc(r["news_count"])}'
                f'{"（强 " + str(r["news_strong"]) + "）" if r["news_strong"] else ""}</td></tr>')

    tbody = "".join(_trow(r) for r in trows) or \
        '<tr><td colspan="10" class="mut">本次无题材</td></tr>'

    def _brow(it: dict) -> str:
        m = it.get("metrics") or {}
        return (f'<tr><td>{_esc(it["name"])}<br><span class="mut">{_esc(it["ts_code"])}</span></td>'
                f'<td>{_esc(it["theme"])}</td><td>{_esc(it["theme_stage"])}</td>'
                f'<td>{_esc(it["last_close"])}</td>'
                f'<td class="ok">{_esc(it["buy_low"])} ~ {_esc(it["buy_high"])}</td>'
                f'<td class="bad">{_esc(it["stop_loss"])}</td>'
                f'<td class="ok">{_esc(it["take_profit_1"])}</td>'
                f'<td>{_esc(m.get("risk_pct"))}%</td><td>{_esc(m.get("reward_pct"))}%</td>'
                f'<td>{_esc(it["route"])}</td></tr>')

    bbody = "".join(_brow(it) for it in buy) or \
        ('<tr><td colspan="10" class="mut">无 —— 题材阶段或风险预算不满足。'
         '这本身是有效结论（不硬凑推荐）。</td></tr>')

    def _wrow(it: dict) -> str:
        return (f'<tr><td>{_esc(it.get("theme"))}</td>'
                f'<td>{_esc(it.get("theme_stage") or "—")}</td>'
                f'<td>{_esc(it.get("name") or "—")}</td>'
                f'<td>{_esc(it.get("reason") or it.get("verdict") or "")}</td></tr>')

    wbody = "".join(_wrow(it) for it in watch[:60]) or \
        '<tr><td colspan="4" class="mut">无</td></tr>'

    un = res.get("unresolved_themes") or []
    unote = ""
    if un:
        items = "".join(f'<li><code>{_esc(u["theme"])}</code>：{_esc(u["reason"])}</li>'
                        for u in un)
        unote = (f'<div class="note"><b>题材名未绑定 A 股同花顺指数（{len(un)} 个）</b>'
                 f' ⇒ 本次无板块数据可判、无候选。这不是「没有行情」，'
                 f'而是「A 股没有该题材的同花顺概念指数」。<ul>{items}</ul></div>')

    act = pick.get("action") or {}
    ahtml = ""
    ao, b = act.get("orders"), act.get("budget")
    if ao and b:
        g = act["gate"]
        tier_cn = {"attack": "进攻", "neutral": "中性", "defend": "防守"}.get(
            g.get("tier"), "?")
        checks = "".join(
            f'<li class="{"warn" if c["hit"] else "mut"}">{_esc(c["name"])}：'
            f'{"命中" if c["hit"] else "未命中"} —— {_esc(c["detail"])}</li>'
            for c in g.get("checks") or [])

        def _orow(r: dict) -> str:
            return (f'<tr><td>{_esc(r["name"])}<br>'
                    f'<span class="mut">{_esc(r["ts_code"])}</span></td>'
                    f'<td>{_esc(r["theme"])}</td>'
                    f'<td class="ok">{_esc(r["buy_high"])}</td>'
                    f'<td class="bad">{_esc(r["stop_loss"])}</td>'
                    f'<td class="ok">{_esc(r["take_profit_1"])}</td>'
                    f'<td>{_esc(r["risk_pct"])}%</td>'
                    f'<td>{_esc(r["w_target_pct"])}%</td>'
                    f'<td>{_esc(r["shares"]) if r.get("shares") else "—"}</td></tr>')

        orows = "".join(_orow(r) for r in ao["rows"]) or \
            ('<tr><td colspan="8" class="mut">空 —— 低吸路径本日无候选。'
             '「强势股（含涨停身位）」不在回测宇宙内，故不进挂单池（见上表可下单清单）。'
             '</td></tr>')
        cap_note = (f'清单 {b["n_candidates"]} 只 → 按止损距离升序截断至 '
                    f'<b>{b["keep_n"]}</b> 只（超并发上限放弃 {b["drop_n"]} 只）；'
                    f'目标权重合计 <b>{b["keep_target_w_pct"]}%</b> / 上限 '
                    f'<b>{b["cap_pct"]:.0f}%</b>。'
                    + ('' if b.get("capital_considered")
                       else ' 当前为<b>不考虑本金</b>口径（--capital 0）：只给价位与'
                            '目标权重，不输出股数与金额。'))
        ahtml = f"""<h2>四、挂单池与仓位（回测定稿口径）</h2>
<div class="note">环境档位 <b>{_esc(tier_cn)}</b>，最多并发 <b>{_esc(g.get("max_pos"))}</b> 笔、
总仓位上限 <b>{_esc(g.get("cap_pct"))}%</b>；每题材挂 <b>{_esc(act.get("per_theme"))}</b> 只、
候选宇宙 = <b>低吸路径</b>（与回测 <code>build_plans</code> 的 <code>ok</code> 池对齐）。
环境档位判据：<ul>{checks}</ul>
当日梯队总览来源：<code>{_esc(act.get("ladder_today_source") or "—")}</code>
（上一期 <code>{_esc(act.get("ladder_prev_date") or "—")}</code>）。
{_esc(cap_note)}</div>
<table><thead><tr><th>标的</th><th>题材</th><th>挂单价</th><th>止损</th><th>止盈</th>
<th>止损距离</th><th>目标权重</th><th>股数</th></tr></thead>
<tbody>{orows}</tbody></table>"""
    elif act.get("error"):
        ahtml = (f'<h2>四、挂单池与仓位</h2><div class="note">计算失败：'
                 f'{_esc(act["error"])}（推荐清单不受影响）</div>')

    stnotes = "".join(f'<li>{_esc(c)}</li>' for c in CAVEATS)
    src_note = ""
    if not overlay:
        src_note = ('<div class="note">本次<b>未使用</b>实时叠加层：行情侧为官方日频数据'
                    '（收盘后发布）。若在盘中运行，同一命令会改用实时行情合成当日 bar。'
                    '</div>')
    else:
        src_note = (f'<div class="note">本次使用<b>实时叠加层</b>：日频四源（daily / '
                    f'limit_list_d / kpl_list / ths_daily）盘中不发布，故用腾讯实时行情'
                    f'（快照 {_esc(rt.get("n_quotes"))} 只，行情时间 '
                    f'{_esc(rt.get("quote_ts") or "—")}）合成「当日未完成 bar」。'
                    f'<b>只做兜底</b>：官方当日数据一旦发布即自动退回官方口径。</div>')
    tsf = rt.get("intercepted") or {}
    inter = ("、".join(f"{k}×{v}" for k, v in sorted(tsf.items())) or "无")

    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>统一选股推荐 · {_esc(pick['as_of'])}</title>
<style>{CSS}</style></head>
<body><div class="wrap">
<h1>统一选股推荐（每次运行 = 最新舆情 + 最新数据）</h1>
<div class="sub">基准日 <b>{_esc(pick['as_of'])}</b> ·
生成于 {_esc(pick.get('generated_at'))} ·
时点 <b>{_esc(rg['moment_cn'])}</b> ·
数据模式 <b>{'实时叠加' if overlay else '官方收盘'}</b></div>

<div class="grid">{cards}</div>
{src_note}
<div class="note">题材发现 = 涨停梯队（<code>{_esc(tm.get('ladder_date') or '—')}</code>，
落后 {_esc(tm.get('ladder_stale_days'))} 天） ∪ 最新舆情
（<code>{_esc(tm.get('news_date') or '—')}</code>，落后 {_esc(tm.get('news_stale_days'))} 天；
读入 {_esc(tm.get('news_rows'))} 行，政策正面 {_esc(tm.get('news_policy_positive'))} 条，
命中题材 {_esc(tm.get('news_matched_rows'))} 行）。<b>消息定方向，量价定个股</b>——
个股层不掺任何消息打分。叠加层本次拦截调用：{_esc(inter)}。</div>

<h2>一、可下单推荐（题材阶段 ✔ + 风险预算 ✔）</h2>
<table><thead><tr><th>标的</th><th>题材</th><th>阶段</th><th>现价</th>
<th>买区</th><th>止损</th><th>止盈</th><th>止损距离</th><th>止盈距离</th>
<th>路径</th></tr></thead><tbody>{bbody}</tbody></table>
<div class="note">清单顺序 = <b>止损距离升序</b>（同样 1% 账户风险能放下更大仓位），
<b>不是</b>收益预测。「止损距离」即买入价到止损位的比例；越小代表同样风险预算能放的仓位越大。
盈亏比（rr）仅作展示 —— 挂单口径回测实测胜率随 rr 单调下降，故不作筛选键。</div>
{unote}

<h2>二、题材清单（阶段判定与来源）</h2>
<table><thead><tr><th>题材</th><th>来源</th><th>确认路径</th><th>阶段</th>
<th>可买</th><th>涨停家数</th><th>最高板</th><th>量比(5v20)</th>
<th>同花顺指数</th><th>舆情</th></tr></thead><tbody>{tbody}</tbody></table>

<h2>三、观望 / 不符合阶段（不推荐买入）</h2>
<table><thead><tr><th>题材</th><th>阶段</th><th>标的</th><th>原因</th></tr></thead>
<tbody>{wbody}</tbody></table>

{ahtml}

<h2>五、已知局限</h2>
<ul>{stnotes}</ul>

<div class="foot">本报告由 quant-dragon 统一入口 <code>engine.pick</code> 自动生成 ·
数据源：tushare（官方日频）+ 腾讯行情 <code>qt.gtimg.cn</code>（盘中叠加） ·
<b>不构成投资建议</b></div>
</div></body></html>
"""


def _write(pick: dict, print_only: bool = False) -> dict:
    """落盘：报告 + 结构化 JSON（固定名 + 时间戳名）+ 既有口径产物。"""
    stamp = datetime.now(SHANGHAI).strftime("%H%M")
    html = render(pick)
    paths = {
        "html": REPORT_DIR / f"pick-{pick['as_of']}.html",
        "html_latest": REPORT_DIR / "pick-latest.html",
        "json": LIVE_DIR / f"pick_{pick['as_of']}_{stamp}.json",
        # ★ 同时产出**既有口径产物** `theme_pick_<as_of>.json`：下游
        #   `build_playbook` / `settle_playbook` / `snapshot_members` / `smoke`
        #   读的就是它。不另起一套格式 —— 否则「统一入口」会变成第三种口径。
        "theme_pick_json": REPORT_DIR / f"theme_pick_{pick['as_of']}.json",
    }
    if print_only:
        return {"written": False, "paths": {k: str(v) for k, v in paths.items()}}
    LIVE_DIR.mkdir(parents=True, exist_ok=True)
    # ★ 这几个产物是「本次运行的结论」，语义就是**永远代表最新一次** ⇒ 直接覆写。
    #   用户 2026-10-13 已明确取消「已封存件不许改写」的门禁；留档靠时间戳 JSON。
    paths["html"].write_text(html, encoding="utf-8")
    paths["html_latest"].write_text(html, encoding="utf-8")
    paths["json"].write_text(json.dumps(pick, ensure_ascii=False, indent=2),
                             encoding="utf-8")
    try:
        from datahub.freeze import REFUSED_STATUSES, frozen_write_json
        _st, _det = frozen_write_json(paths["theme_pick_json"],
                                      pick.get("result") or {},
                                      label="theme_pick", artifact_date=pick["as_of"],
                                      force=True, indent=2)
        if _st in REFUSED_STATUSES:
            print(f"[pick] ⚠ theme_pick_{pick['as_of']}.json 写入状态 {_st}",
                  file=sys.stderr)
    except Exception as e:  # noqa: BLE001
        print(f"[pick] ⚠ 口径产物 theme_pick 写入失败（{type(e).__name__}: "
              f"{str(e)[:80]}）—— 报告不受影响", file=sys.stderr)
    return {"written": True, "paths": {k: str(v) for k, v in paths.items()}}


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=None,
                    help="基准日 YYYYMMDD；不传则自动判定（盘中=今日，收盘/非交易日=最近完成交易日）")
    ap.add_argument("--ladder-top", type=int, default=5, help="梯队题材最多取几个")
    ap.add_argument("--news-top", type=int, default=5, help="消息题材最多取几个")
    ap.add_argument("--top", type=int, default=3, help="每题材最多几只候选")
    ap.add_argument("--no-overlay", action="store_true",
                    help="关闭实时叠加层（只用官方日频数据；盘中会得不到当日数据）")
    ap.add_argument("--print-only", action="store_true", help="只打印，不落盘")
    ap.add_argument("--capital", type=float, default=0.0,
                    help="账户本金（元）。★ 默认 0 = **不考虑本金**：只给价位与目标权重，"
                         "不输出股数金额。传 100000 则给出股数与金额。")
    ap.add_argument("--per-theme", type=int, default=1,
                    help="每题材进挂单池几只（回测定稿口径 = 1）")
    ap.add_argument("--no-fetch-news", action="store_true",
                    help="关闭「当日舆情缺失时自动补抓」。默认**开启** —— 定时任务 09:00 跑的是"
                         "基准日（= 昨天），当天的舆情从未被抓过，不补抓会让盘中推荐用上一期舆情"
                         "（2026-10-14 实测踩坑）。")
    args = ap.parse_args()

    pick = run(as_of=args.date, overlay=not args.no_overlay,
               ladder_top=args.ladder_top, news_top=args.news_top,
               top=args.top, with_intraday=False,
               capital=args.capital, per_theme=args.per_theme,
               fetch_news=not args.no_fetch_news)
    print(brief(pick), file=sys.stderr)
    # ★ 推送表格走 **stdout**（与诊断信息分离）⇒ 定时任务可「原样粘贴」。
    #   ★ 铁律：**stdout 必须只有表格本体**，任何诊断行/路径行/空行都不得混入
    #     —— 否则定时任务粘贴时会把诊断噪音一起推给用户（2026-10-13 实测踩坑）。
    print(md_tables(pick), file=sys.stdout)
    paths = _write(pick, print_only=args.print_only)
    if paths["written"]:
        print(f"[pick] → {paths['paths']['html']}", file=sys.stderr)
        print(f"[pick] → {paths['paths']['html_latest']}", file=sys.stderr)
        print(f"[pick] → {paths['paths']['json']}", file=sys.stderr)
    else:
        print("[pick] --print-only：未落盘", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
