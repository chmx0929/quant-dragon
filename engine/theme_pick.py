#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""板块初期选股 + 买卖点方案 —— 一站式流水线。

回答浩哥的两个问题：
  Q1「板块行情初期适合买入的股票进行推荐」
      → 先用 stage.py 判定板块阶段，只在「启动期 / 发酵期」给出买入推荐
  Q2「根据量价等信息给出建议买入价和卖出价」
      → 用 levels.py 给出买入区间 / 止损 / 止盈 / 风险收益比

完整流程
--------
  1. 题材阶段判定（stage）        → 过滤掉不适合买入的阶段
  2. 题材内潜力龙头筛查（candidate）→ 得到候选股票池
  3. 逐只计算买卖点（levels）     → 得到可执行价位
  4. 综合排序 + 输出              → 报告 + JSON

★ 核心纪律（fail-closed）
  - 阶段不是「启动期/发酵期」→ 不给买入推荐，只提示观望
  - **可下单闸门 = 风险预算**（止损距离 <= 30% 且 止盈距离 >= 10%），
    不是盈亏比。旧的 rr >= 2.0 闸门已废弃 —— 挂单口径回测实测胜率随 rr
    **单调下降**（rr∈[1.0,1.5) 胜率 52.9%，rr≥3.0 仅 33.2%），旧闸门恰好拦掉了
    表现最好、占样本 73% 的那一档，导致线上长期输出 0 条推荐。
  - 所有价位都是「风险预算」而非预测，报告中必须声明

用法
----
  python -m engine.theme_pick --date 20260929 --themes 房地产,PCB,创新药

下游
----
  `scripts/build_playbook.py` 把本模块的输出变成可执行的交易计划书
  （环境档位 → 总仓位上限；固定分数风险法 → 每只买多少股）。
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import config.settings as _settings_mod  # noqa: E402
from config.settings import DATA_DIR, REPORT_DIR, resolve_trade_date  # noqa: E402
from datahub.freeze import REFUSED_STATUSES, frozen_write_json  # noqa: E402
from quant.limit_up.stage import classify  # noqa: E402
from quant.screen.candidate import screen  # noqa: E402
from quant.screen.levels import plan  # noqa: E402
from config.strategy import (  # noqa: E402
    STAGE_GATE_ENABLED, THEME_GATE_ENABLED, THEME_GATE_MAX_BROKEN, THEME_GATE_MIN_LIMIT)
from config.production import CONTRACT, CONTRACT_HASH  # noqa: E402
from quant.screen.intraday import build_plan as build_intraday_plan  # noqa: E402

# ★ 消息驱动（2026-09-30 新增）：题材来源不再只有涨停梯队。
#   用户初衷是「因为政策或利好去触发选股」，此前整条链路只读量价、
#   消息只写不读 ⇒ 政策利好对推荐零影响。现在把消息接进来：
#     ladder（涨停梯队） ∪ 消息（政策/利好） 两类题材来源合并。
from quant.news.theme_map import build_map as build_news_map  # noqa: E402
from quant.news.theme_map import pinned_ts_code  # noqa: E402

LADDER_DIR = DATA_DIR / "limit_up"   # ★ 与 quant/limit_up/engine.py 落盘路径一致

# ---------------- 题材名归一化（★ 实测发现的一致性缺陷）----------------
#
# 问题：同一个板块，ladder 与消息会给出**不同名字**，被当成两个题材处理。
#   实测（2026-09-30）：ladder 输出「房地产开发」（命中 861292.TI，仅 10 只成分股），
#   消息映射输出「房地产」（命中 881153.TI，88 只）—— 二者是同一板块，
#   却各自跑一遍 classify/candidate，浪费配额、且清单里出现两份地产股。
#
# 策略：把**已知的窄名/异名**归一到**宽名（概念段真名）**。
#   · 只做「已验证确认等价」的映射，不猜（猜错会把无关板块合并）。
#   · 归一化只影响**去重与展示**；`ladder` 内部数据不动，避免影响其他链路。
THEME_ALIAS: dict[str, str] = {
    "房地产开发": "房地产",       # 861292(10只) → 881153(88只)
    "房地产管理和开发": "房地产",
    "房地产服务": "房地产",
    "住宅开发": "房地产",
}


def _canon(theme: str) -> str:
    """题材名归一化：异名 → 标准名。"""
    return THEME_ALIAS.get(theme, theme)

# ★ 低吸候选器（实证：板块初期买"未涨停+放量"优于追涨停）
import importlib.util as _ilu  # noqa: E402

_ls = _ilu.spec_from_file_location(
    "low_absorb", str(ROOT / "scripts" / "low_absorb.py"))
_lm = _ilu.module_from_spec(_ls)
_ls.loader.exec_module(_lm)          # type: ignore[union-attr]
find_low_absorb = _lm.find_low_absorb


def split_theme_names(raw: str) -> list[str]:
    """把 kpl 的**复合题材名**拆成题材名列表（纯函数，便于行为断言）。

    ★ 实测（`scripts/audit_label_sources.py`）：kpl `theme` 用「、」分隔多题材，
      当日 39/39 只涨停股都是复合名（如「AI视频、AI应用」）。
      旧代码按 `"+"` 切分 ⇒ **死分支**。这里统一容错「、」「，」「,」「+」四种分隔符。
    """
    s = str(raw or "").replace("＋", "+")
    for sep in ("，", ",", "+"):
        s = s.replace(sep, "、")
    return [x.strip() for x in s.split("、") if x.strip()]


def expand_ladder_themes(ladders: list[dict], top: int = 5, *,
                         multi: bool = True) -> list[str]:
    """把当日涨停梯队列表展开成题材名列表（**纯函数**：不读盘、不联网）。

    `multi=True`（新默认，2026-10-13 用户指示「一股可以多个题材」）：
      按梯队组序（上游已按 `-limit_count, -max_boards` 排好）把每个组**展开成它携带的
      全部题材名**，逐个纳入，直到集齐 `top` 个 ⇒ 一只股票可经由**任意一个**题材进入候选。
    `multi=False`（旧行为，保留可复现 / A-B）：只看前 `top` 个组、每组只取**第一个**名字。

    ⚠️ 为什么这算「策略改动」而不是「展示改动」：题材名是 ladder 的**分组键**，
      候选池按题材名去取同花顺成分股 ⇒ 改名集合 = 换候选宇宙。
      故本轮同时补了 A/B 回测（`scripts/backtest_theme_multilabel.py`）。
    """
    # multi=False 时严格复现旧行为：只看前 top 个组（不是「凑够 top 个名字」）
    src = list(ladders) if multi else list(ladders)[:top]
    out: list[str] = []
    for l in src:
        names = split_theme_names(l.get("theme") or "")
        if not names:
            continue
        if not multi:
            names = names[:1]
        for th in names:
            if th not in out:
                out.append(th)
        if len(out) >= top:
            break
    return out[:top]


def _ladder_themes(date: str, top: int = 5, *, multi: bool = True) -> list[str]:
    """从当日涨停梯队取活跃题材名（原有的题材来源）。

    ★ 2026-10-13（用户指示「改成一股可以多个题材」）—— **一股多题材**落地在这一层。
      实测事实：kpl 的 `theme` 是**复合题材名**，用「、」分隔（当日 39/39 只涨停股
      都是复合名，如「AI视频、AI应用」）。而旧实现写的是 `split("、")[0]`
      ⇒ **一只票的第 2 个题材永远进不了候选**。

    展开逻辑见 `expand_ladder_themes`（纯函数）；本函数只负责读盘。
    """
    import json as _json
    p = LADDER_DIR / f"ladder_{date}.json"
    if not p.exists():
        return []
    try:
        d = _json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return []
    return expand_ladder_themes(d.get("ladders") or [], top=top, multi=multi)


def resolve_themes(date: str, explicit: list[str] | None = None,
                   source: str = "both", news_top: int = 5,
                   ladder_top: int = 5, *, ladder_multi: bool = True,
                   verify_news: bool = True,
                   llm_judge: bool = False) -> tuple[list[str], dict]:
    """解析当日要处理的题材清单，并标注每个题材的**来源与确认路径**。

    ★ 2026-09-30 改造：这是「政策/利好驱动选股」的入口。

    来源
    ----
    source = "both"    : ladder ∪ 消息（默认，用户定稿）
    source = "news"    : 只要消息题材（纯政策驱动）
    source = "ladder"  : 只要涨停梯队（改造前的旧行为，保留可复现）

    ★ 2026-10-13 新增
    -----------------
    ladder_multi : True（新默认）→ 梯队题材展开为**全部题材名**（一股可多题材）。
    verify_news  : True（新默认）→ 消息题材做**固定绑定校验**（fail-closed）：
                   绑定不到 A 股同花顺指数的题材名被剔除，记入 `news_unresolved`。
                   仅线上路径打开；回测/离线请传 False（省 5000+ 次调用）。

    分层确认路径（★ 用户定稿：强信号不等涨停，弱信号等）
    ---------------------------------------------------
    每个题材带一个 `route`：
      · "消息-强信号"   : 命中 STRONG_POSITIVE / 权威机构发文的政策题材
                          → **允许在无涨停时直接进入选股**（政策首日）
      · "消息-弱信号"   : 仅一般政策工具命中的题材
                          → **仍要求 ladder 有涨停确认**（fail-closed，与现状一致）
      · "涨停梯队"      : 来自 ladder 的题材，按原逻辑（classify 内部判阶段）

    重要：本函数**不判断能否买入** —— 那仍由 `stage.classify` 的 fail-closed
    闸门决定。本函数只决定「处理哪些题材」以及「该题材走哪条确认路径」。
    """
    meta: dict[str, dict] = {}
    # ★ LLM 缓存（跨题材去重，省 token）
    _llm_cache: dict = {}

    nm = build_news_map(date, verify=verify_news, llm_judge=llm_judge,
                        llm_cache=_llm_cache)
    # 消息题材也归一化（防御：若 DOMAIN_MAP 未来写了窄名，这里统一）
    news_themes = [_canon(t) for t in nm.get("themes", {}).keys()]
    # 去重保序（归一化后可能出现重复）
    _seen_n: set[str] = set()
    news_themes = [t for t in news_themes if not (t in _seen_n or _seen_n.add(t))]
    news_lookup = {_canon(k): v for k, v in nm.get("themes", {}).items()}
    strong_themes = {_canon(t) for t in (nm.get("strong_themes") or [])}

    ld_themes = [_canon(t) for t in _ladder_themes(date, top=ladder_top,
                                                   multi=ladder_multi)]
    _seen_l: set[str] = set()
    ld_themes = [t for t in ld_themes if not (t in _seen_l or _seen_l.add(t))]

    ordered: list[str] = []
    if source in ("both", "news"):
        # 消息题材优先（按强信号条数排序，build_news_map 已排好）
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
                # ★ 样例按语义标签细分 —— 报告里能说明「凭什么归到这个题材」
                "news_by_label": {k: v for k, v in (d.get("by_label") or {}).items()},
                "samples": d.get("strong_samples") or d.get("samples") or [],
                # ★ 2026-10-13：舆情 → 题材的**固定绑定**（钉死指数，下游不再模糊匹配）
                "ths_code": d.get("ths_code", ""),
                "ths_verified": bool(d.get("ths_verified", False)),
            }
    if source in ("both", "ladder"):
        for t in ld_themes:
            if t in meta:
                # ★ 该题材同时有消息与涨停 —— 标注为「双来源」，保留消息路径
                meta[t]["source"] = "消息+涨停梯队"
                continue
            meta[t] = {"source": "涨停梯队", "route": "涨停梯队",
                       "news_count": 0, "news_strong": 0,
                       # 梯队题材没有人工绑定表 ⇒ 运行时按 A 股口径自动解析并登记
                       "ths_code": pinned_ts_code(t),
                       "ths_verified": False}
            if t not in ordered:
                ordered.append(t)

    # 无任何题材来源时给出诊断（调用方据此决定是否报错）
    diag = {
        "ladder_themes": ld_themes,
        "ladder_multi": bool(ladder_multi),
        "news_themes": news_themes,
        "news_strong_themes": sorted(strong_themes),
        "news_unresolved": nm.get("unresolved") or [],
        "news_verified": bool(verify_news),
        "news_rows": nm.get("news_file_rows", 0),
        "news_policy_positive": nm.get("policy_positive", 0),
        "news_matched_rows": nm.get("matched_rows", 0),
        # ★ 方案 C（2026-10-23）：LLM 兜底发现（只展示、未回测、不进选股闸门）
        "llm_discovered": nm.get("llm_discovered") or [],
        # ★ 交叉验证（2026-10-23）：关键词已分类消息的 LLM 复核（一致/分歧，只提示）
        "llm_crosscheck": nm.get("llm_crosscheck") or [],
        "llm_judge": bool(llm_judge),
        "source": source,
    }
    return ordered, {"by_theme": meta, **diag}


def _name_map(pro) -> dict[str, str]:
    """代码 → 名称；取不到返回 `{}`（名称缺失只影响展示，不影响价位计算）。"""
    try:
        nb = pro.stock_basic(exchange="", list_status="L", fields="ts_code,name")
        return {str(r["ts_code"]): str(r["name"]) for _, r in nb.iterrows()}
    except Exception:  # noqa: BLE001
        return {}


# ★ 2026-10-18：强势股路径不进可下单清单。
# 该路径标的是首板/二板/近涨停（= 追涨停组 A），实测 -1.40%/笔、胜率 39.3%，
# 是全项目唯一「方向被证否却仍在供货」的路径；且 candidate.py 的 score 把
# 「涨停身位」当加分项（首板+3.0/二板+2.0），等于系统性优选负期望标的。
STRONG_ROUTE_NO_BUY = True
_STRONG_PREFIX = "强势股"


def _buy_allowed(pl, route: str) -> bool:
    """强势股路径只作观察；低吸路径按风险预算闸门。"""
    if STRONG_ROUTE_NO_BUY and str(route).startswith(_STRONG_PREFIX):
        return False
    return bool(pl.feasible)


def _mk_item(c: dict, pl, th: str, st, route: str,
             intraday_day: str | None = None) -> dict:
    """把候选 + 买卖点方案合并成一条可执行的建议。

    intraday_day 不为空时，额外附上分时执行方案（日内时点与信号）。
    """
    item = {
        "theme": th, "theme_stage": st.stage_cn, "route": route,
        "ts_code": c["ts_code"], "name": pl.name,
        "candidate_score": c["score"],
        "candidate_reason": c["reason"],
        "last_close": pl.last_close,
        "buy_low": pl.buy_low, "buy_high": pl.buy_high,
        "stop_loss": pl.stop_loss,
        "take_profit_1": pl.take_profit_1,
        "take_profit_2": pl.take_profit_2,
        "rr_ratio": pl.rr_ratio,
        "feasible": _buy_allowed(pl, route),
        "entry_mode": getattr(pl, "entry_mode", "next_open"),
        "entry_trigger": pl.entry_trigger,
        "exit_trigger": pl.exit_trigger,
        "verdict": pl.verdict,
        "atr_pct": pl.atr_pct,
        "is_limit_up": pl.metrics.get("is_limit_up", False),
        "metrics": pl.metrics,
        # ★★ 2026-10-26：**必须透传候选器的原始指标**（含 `vol_ratio` 量能、
        #   `amount_yi` 成交额、`pct_chg`）。`pl.metrics` 是**价位**指标
        #   （bars/last_pct_chg/risk_pct/reward_pct），会把候选器的量能字段**覆盖掉**
        #   ⇒ 下游「按量能排序」拿不到数据，只能从 `candidate_reason` 的文本里猜
        #   （"放量1.9x"），既脆弱又不可复现。
        #   与 `sel_rank` 丢失（2026-10-21）是**同一类**问题：字段在中间层被静默丢弃，
        #   不报错、不触发任何闸门。
        "cand_metrics": c.get("metrics") or {},
        #: 量能：当日成交额 / 前 5 日均额（低吸闸门要求 ≥1.2x）。
        #: 顶层冗余一份，便于 `build_orders` 排序直接用；缺失为 None（不臆造 0）。
        "vol_ratio": (c.get("metrics") or {}).get("vol_ratio"),
        "notes": pl.notes,
        # ★★ 2026-10-21：**必须透传 `sel_rank`**。
        #   `find_low_absorb` 按 `SELECT_MODE`（现为 small）排序并给每个候选打了
        #   `sel_rank`（0 = 组内最优），但 `_mk_item` 显式重组字段时把它丢掉了
        #   ⇒ 下游 `build_orders` 判定「没有位次」→ **回退 stable_sample**，
        #   于是 `small` 在线上**从未生效**，而产物里看不出异常。
        #   实测 20261021 盘前 pick：picks 的 `selection` 与 `sel_rank` 全是 None。
        #   教训同 §10.5 两个 bug：**字段在中间层被丢掉**，不报错、不触发闸门。
        "sel_rank": c.get("sel_rank"),
        "selection": c.get("selection"),
    }
    # 分时执行方案（仅对可执行的标的花费额外调用）
    if intraday_day and pl.feasible:
        try:
            ip = build_intraday_plan(
                c["ts_code"], intraday_day, name=pl.name,
                buy_low=pl.buy_low, buy_high=pl.buy_high, day_stop=pl.stop_loss)
            item["intraday"] = {
                "date": intraday_day,
                "vwap": ip.vwap_day, "day_low": ip.day_low, "day_high": ip.day_high,
                "intraday_stop": ip.intraday_stop,
                "signals": ip.signals,
                "action_script": ip.action_script,
                "time_slots": ip.time_slots,
            }
        except Exception as e:  # noqa: BLE001
            item["intraday"] = {"error": f"分时方案失败: {e}"}
    if STRONG_ROUTE_NO_BUY and str(route).startswith(_STRONG_PREFIX):
        item.setdefault("notes", []).append(
            "★ 强势股路径仅作观察，不进入可下单清单（追涨停组实测 -1.40%/笔）")
        item.setdefault("buy_blocked_reason", "强势股路径未通过方向验证")
    return item


def theme_gate_ok(metrics: dict | None) -> bool:
    """题材闸门：指数站上 MA20 + 涨停家数 ≥3 + 炸板率 <0.5。"""
    m = metrics or {}
    return (bool(m.get("above_ma20"))
            and int(m.get("limit_count") or 0) >= THEME_GATE_MIN_LIMIT
            and float(m.get("broken_ratio") or 0.0) < THEME_GATE_MAX_BROKEN)


def buy_blocked_layer(*, unbound: bool = False, data_missing: bool = False,
                      gate_ok: bool = True, stage_ok: bool = True) -> str:
    """题材没进「可下单」的原因落在哪一层（纯函数，便于断言）。

    ★ 2026-11-14：`data_missing` 单独一档 —— 指数取不到数时 `theme_gate_ok({})`
      同样返回 False，若不分档，复盘会把「数据问题」读成「策略把票拦了」。
    优先级：未绑定指数 > 数据缺失 > 题材闸门 > 阶段。
    """
    if unbound:
        return "theme_unbound"
    if data_missing:
        return "theme_data_missing"
    if not gate_ok:
        return "theme_gate"
    if not stage_ok:
        return "theme_stage"
    return "ok"


def summarize_unresolved(theme_index: dict[str, dict]) -> list[dict]:
    """把「题材名 → 指数绑定」表里**失败**的条目摘出来（纯函数，便于行为断言）。

    ★ 与 `theme_map.build_map` 的 `unresolved` 同构：让「今天有哪些题材名落不到
      A 股指数上」成为**可核对的产物字段**（可被报告 / 闸门检查），
      而不是只留在 stderr 里（纪律 33③：降级不得只 `pass`）。
    排序按题材名 —— 确定性（纪律 6）。
    """
    return [
        {"theme": t, "reason": v.get("how") or "", "ths_code": v.get("ths_code") or ""}
        for t, v in sorted(theme_index.items()) if not (v.get("ths_code") or "")
    ]


def run(date: str, themes: list[str], top_candidates: int = 3,
        theme_meta: dict | None = None, strong_relax: bool = False,
        no_limit_confirm: bool = False,
        with_intraday: bool = True) -> dict:
    """`with_intraday=False` 时跳过「分时执行方案」（每只可执行标的一次 `stk_mins`
    调用）—— 统一入口 `engine.pick` 用它，因为盘中分时口径与回测不同源、
    且会显著拉长运行时间（该分时模块本身经实证**无改善建仓成本的证据**）。"""
    from datahub.rate_limit import get_pro
    from quant.ths_concept.resolve import resolve_theme
    pro = get_pro()
    nm = _name_map(pro)

    tmeta = (theme_meta or {}).get("by_theme", {}) or {}

    # ★ 2026-10-13（用户指示「确保舆情能正确对应到题材」）：
    #   把每个题材名**只解析一次**，钉到唯一确定的 A 股同花顺指数，再传给三条路径。
    #   此前 `classify` / `find_low_absorb` / `screen` **各自** find_ths_index 一次
    #   （子串匹配），同一题材名可能在不同位置落到不同指数 —— 已知陷阱：
    #   医药→医药电商、芯片→存储芯片、光伏→光伏建筑一体化（`reports/theme-source-20261013.html`）。
    #   现在：消息题材用**人工绑定表**（THS_VERIFIED，已过 resolve_pinned 校验）；
    #        梯队题材按 A 股 + 新鲜度口径**自动解析**并登记；解析不到则记为失败原因
    #        （不再静默 —— 与 `theme_ctx.error_detail` 同一思路）。
    theme_index: dict[str, dict] = {}
    for th in themes:
        tm = tmeta.get(th, {})
        code = str(tm.get("ths_code") or pinned_ts_code(th) or "")
        how = "绑定表(人工校验)" if code else ""
        if not code:
            try:
                r = resolve_theme(pro, th, date)
                if r.ok:
                    code, how = r.ths_code, f"自动解析(A股+新鲜度: {'精确' if r.exact else '子串'})"
                else:
                    how = f"解析失败：{r.reason}"
            except Exception as e:  # noqa: BLE001
                how = f"解析异常：{type(e).__name__}: {str(e)[:60]}"
        theme_index[th] = {"ths_code": code, "how": how}
        if not code:
            print(f"[theme_pick] ⚠ 题材「{th}」未能绑定 A 股指数：{how}",
                  file=sys.stderr)

    out: dict = {
        "date": date,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        # ★ 2026-11-14：生产契约指纹（报告/健康/复盘可核对“这是哪套策略”）
        "strategy_id": CONTRACT["strategy_id"],
        "contract_hash": CONTRACT_HASH,
        # ★ 2026-11-14：数据未发布导致日期回退时，把成因写进产物（此前只写不读）。
        "data_pending_date": str(_settings_mod.DATA_PENDING_DATE or ""),
        "themes": {},
        "buy_recommendations": [],
        "watch_only": [],
        # ★ 题材来源诊断（可回溯「这个题材为什么被处理」）
        "theme_source": {k: v for k, v in (theme_meta or {}).items() if k != "by_theme"},
        # ★ 题材名 → 指数的固定绑定（可回溯「这个题材算在哪个指数上」）
        "theme_index": theme_index,
        # ★ 2026-10-13：绑定失败的题材**单独成表**（与 `theme_map.build_map` 的
        #   `unresolved` 同构）—— 便于报告/闸门核对「今天有哪些题材名落不到 A 股指数上」，
        #   而不是只留在 stderr 里。
        "unresolved_themes": summarize_unresolved(theme_index),
    }

    gate_blocked = stage_blocked = unbound = data_missing = 0
    for th in themes:
        st = classify(th, date, ths_code=theme_index[th]["ths_code"] or None)
        tm = tmeta.get(th, {})
        route = tm.get("route", "涨停梯队")

        # ★★ 分层确认闸门（2026-09-30 用户定稿；2026-10-01 默认值翻转为 fail-closed）
        #   弱信号政策题材 / 涨停梯队题材：仍要求「有资金启动」= 该题材当日有涨停。
        #   强信号政策题材：**默认也要求涨停确认**（fail-closed）。
        #   ⇒ 样本外 A/B 回测（2026-10-01，241 交易日）显示「不等涨停」的放宽
        #      **没有正增量**（Δ 4 正 2 负、无单调性、A/B 都跑输上证）。
        #      放行路径改为**显式 opt-in**（`--strong-relax`），并保持「未经验证」标注。
        has_limit = int((st.metrics or {}).get("limit_count", 0) or 0) > 0
        strong_news = (route == "消息-强信号" and strong_relax) or no_limit_confirm
        # 默认提示（仅在下面 if/elif 链都不命中时保留）
        gate_note = (f"⚠ 该题材为政策强信号，但放行路径默认关闭（fail-closed）—— "
                     f"需涨停确认（当日 {st.metrics.get('limit_count',0)} 家）。"
                     f"如需做「不等涨停」实验，显式加 --strong-relax"
                     if (route == "消息-强信号" and not strong_relax) else "")
        if not st.buy_allowed and not strong_news:
            gate_note = (f"板块处于「{st.stage_cn}」，不属于适合买入的阶段，"
                         f"暂不推荐个股（建议等回踩/等阶段切换）")
        elif not st.buy_allowed and strong_news:
            # 强信号政策题材：阶段未达可买，但政策力度够 —— 放行并明确标注
            gate_note = (f"⚠ 政策强信号放行（--strong-relax 显式开启）：板块阶段为"
                         f"「{st.stage_cn}」（原本不可买），"
                         f"因命中强政策信号（{tm.get('news_strong',0)} 条）予以放行 —— "
                         f"这是**未经验证的激进路径**，仓位与止损须更严格")
        elif st.buy_allowed and route.startswith("消息-弱信号") and not has_limit:
            gate_note = ("⚠ 弱信号政策题材但当日无涨停（缺资金确认），"
                         "按 fail-closed 规则降级为观望")
        elif st.buy_allowed and route.startswith("消息") and has_limit:
            gate_note = (f"✔ 政策题材 + 涨停确认（当日 {st.metrics.get('limit_count')} 家），"
                         f"走「消息 + 量价双确认」路径")

        blk: dict = {
            "stage": st.stage, "stage_cn": st.stage_cn,
            "buy_allowed": st.buy_allowed,
            "position_hint": st.position_hint,
            "confidence": st.confidence,
            "evidence": st.evidence,
            "metrics": st.metrics,
            "picks": [],
            # ★ 来源与路径（让报告能说明「为什么推荐这个题材」）
            "theme_source": tm.get("source", "外部传入"),
            "confirm_route": route,
            "news_count": tm.get("news_count", 0),
            "news_strong": tm.get("news_strong", 0),
            "news_tools": tm.get("news_tools", []),
            "news_by_label": tm.get("news_by_label", {}),
            "news_samples": (tm.get("samples") or [])[:3],
            # ★ 2026-10-13：题材名绑定的指数（可审计「舆情/题材算在哪个指数上」）
            "ths_code": theme_index[th]["ths_code"],
            "ths_binding": theme_index[th]["how"],
            "ths_verified": bool(tm.get("ths_verified", False)),
        }

        # ★ 2026-11-13 题材闸门（用户定）：指数在 MA20 下方 / 涨停 <3 / 炸板率 >=0.5
        #   一律不给「可下单」。近期双良（核电 MA20 下方）、天虹（农业 MA20 下方、
        #   涨停 1 家）会被这条拦住；这是题材层风险，不是个股问题。
        _tm = st.metrics or {}
        _limit_n = int(_tm.get("limit_count") or 0)
        _broken = float(_tm.get("broken_ratio") or 0.0)
        # ★ 2026-11-14：把「指数取不到数」与「闸门真的拦住」分开计数。
        #   `stage.classify()` 取不到指数序列时返回 `metrics={}`（可能带 `resolve_fail`），
        #   而 `theme_gate_ok({})` 恒为 False ⇒ 旧实现把它计进 `gate_blocked`，
        #   复盘时会把「数据缺失」读成「策略把票拦了」。
        _data_missing = not _tm
        # ★ 2026-11-16：闸门可关。关闭时 _gate_block 恒 True（只记录不拦截），
        #   因为题材池只有 ~12 个，用它们判断整个市场没有意义（详见 config/strategy.py）。
        _gate_ok = theme_gate_ok(_tm)
        _gate_block = bool(_gate_ok or not THEME_GATE_ENABLED)
        blk["theme_gate"] = {"ok": _gate_ok, "above_ma20": bool(_tm.get("above_ma20")),
                             "limit_count": _limit_n, "broken_ratio": _broken,
                             "min_limit": THEME_GATE_MIN_LIMIT,
                             "max_broken": THEME_GATE_MAX_BROKEN,
                             "data_missing": _data_missing,
                             "data_missing_reason": (str(_tm.get("resolve_fail") or "")
                                                     if _data_missing else "")}
        # ★ 2026-11-17：阶段闸门可关（STAGE_GATE_ENABLED=False）。
        #   关闭时阶段只作展示，不再阻止出候选（依据见 config/strategy.py）。
        _stage_ok = bool(st.buy_allowed or strong_news)
        _stage_block = bool(_stage_ok or not STAGE_GATE_ENABLED)
        blk["stage_gate"] = {"ok": _stage_ok, "stage_cn": st.stage_cn,
                             "enabled": bool(STAGE_GATE_ENABLED)}
        if not theme_index[th]["ths_code"]:
            unbound += 1
        elif _data_missing:
            data_missing += 1
        elif not _gate_block:
            gate_blocked += 1
        elif not _stage_block:
            stage_blocked += 1
        # 放行条件：通过题材闸门（关闭时恒通过）且通过阶段闸门（关闭时恒通过）
        allow = _stage_block and _gate_block
        if (st.buy_allowed or strong_news) and _data_missing and not _gate_block:
            gate_note = ("⚠ 题材指数数据缺失（" + str(_tm.get("resolve_fail") or "无指数序列")
                         + "）⇒ 无法判定题材闸门，降为观察；这是**数据问题**，不是策略结论")
        elif _stage_ok and not _stage_block:
            gate_note = f"⚠ 题材阶段不可买（{st.stage_cn}）⇒ 降为观察"
        elif (st.buy_allowed or strong_news) and not _gate_block:
            gate_note = (f"⚠ 题材闸门未过：指数{'在' if not _tm.get('above_ma20') else '站上'}"
                         f"MA20{'下方' if not _tm.get('above_ma20') else ''}、"
                         f"涨停 {_limit_n} 家、炸板率 {_broken:.2f} ⇒ 降为观察")
        if allow:
            if strong_news and not has_limit and not st.buy_allowed:
                blk["evidence"] = list(st.evidence) + [
                    f"★ 政策强信号放行（{tm.get('news_strong',0)} 条强信号 / "
                    f"{tm.get('news_count',0)} 条政策消息），无涨停确认"
                ]
            # ★ 两条选股路径，互为补充：
            #   路径A「低吸」= 买还没涨停的（实证更优，作为主推）
            #   路径B「龙头」= 板块内已有身位的强势股（作为备选）
            # ★ 取票口径（2026-09-30 变更）：find_low_absorb 内部已用确定性抽样
            #   取够 top_candidates 只，并**按 ts_code 升序**返回 —— 此处**不再切片**。
            #   原先写的是 top_n=top_candidates+2 再 [:top_candidates]，
            #   在多取 2 只后按代码序丢尾巴，等于按「沪/深」前缀做系统性剔除。
            la = find_low_absorb(th, date, top_n=top_candidates,
                                 ths_code=theme_index[th]["ths_code"] or None)
            la_cands = la.get("candidates", [])
            blk["low_absorb"] = {
                "total_scanned": la.get("total_scanned"),
                "total_qualified": la.get("total_qualified"),
                "blocked_count": la.get("blocked_count"),
                "blocked_by_reason": la.get("blocked_by_reason") or {},
                "vol_ratio_basis": la.get("vol_ratio_basis"),
                "condition_roles": la.get("condition_roles") or {},
            }
            seen = set()
            for c in la_cands:
                code = c["ts_code"]
                seen.add(code)
                pl = plan(code, date, theme=th, name=c.get("name", code))
                blk["picks"].append(
                    _mk_item(c, pl, th, st, "低吸(未涨停放量)", intraday_day=date if with_intraday else None))
            # 备选：板块内强势股（含涨停身位）
            sc = screen(th, date, top_n=top_candidates,
                        ths_code=theme_index[th]["ths_code"] or None)
            for c in sc.get("candidates", []):
                if c["ts_code"] in seen:
                    continue
                pl = plan(c["ts_code"], date, theme=th,
                          name=c.get("name") or nm.get(c["ts_code"], c["ts_code"]))
                blk["picks"].append(
                    _mk_item(c, pl, th, st, "强势股(含涨停身位)", intraday_day=date if with_intraday else None))

            for it in blk["picks"]:
                # ★ 把来源/路径透传到每条建议上，便于报告与回溯
                it["theme_source"] = blk["theme_source"]
                it["confirm_route"] = route
                it["news_strong"] = blk["news_strong"]
                if it["feasible"] and not (route.startswith("消息-弱信号") and not has_limit):
                    out["buy_recommendations"].append(it)
                else:
                    out["watch_only"].append(it)
        else:
            blk["note"] = gate_note
            out["watch_only"].append({
                "theme": th, "theme_stage": st.stage_cn,
                "theme_source": blk["theme_source"], "confirm_route": route,
                "reason": blk["note"],
                # ★ 2026-11-13：watch_only 可能是“阶段不可买”，也可能是“闸门拦住但
                #   阶段可买”。补两个字段，避免下游把它误读成 buy_allowed=False。
                "theme_gate_ok": bool(_gate_block),
                "theme_data_missing": bool(_data_missing),
                "buy_blocked_layer": buy_blocked_layer(
                    unbound=not theme_index[th]["ths_code"],
                    data_missing=(_data_missing and not _gate_block), gate_ok=_gate_block,
                    stage_ok=_stage_block),
            })
        if allow and gate_note:
            blk["note"] = gate_note

        # ★ 2026-10-13：题材名绑不到 A 股指数时**在结果里显式标注**。
        #   原先只在 stderr 打一行警告，随后照常往下走 ⇒ 线上实测输出里出现
        #   `【电气设备】 置信度0.0 … 板块处于「」` 这种空块，看起来像 bug。
        #   此处只**增补一条说明**，不改任何判定与候选（此类题材本就取不到成分 ⇒
        #   无候选、不可买）⇒ 属展示改动，不是策略改动（纪律 17）。
        if not theme_index[th]["ths_code"]:
            blk["evidence"] = list(blk.get("evidence") or []) + [
                f"★ 题材名未能绑定 A 股同花顺指数 ⇒ 本次无板块数据可判"
                f"（{theme_index[th]['how']}）"
            ]
            blk["binding_failed"] = True

        out["themes"][th] = blk

    # 排序：**止损距离升序**，同值按代码升序（确定性）。
    #
    # ★ 已移除 `candidate_score` 作为排序键（2026-09-30）。两个理由：
    #   ① 组合层回测证实「按打分取 Top」是**负增量**（3 源 × 3 个 N 全为负且
    #      随集中度单调恶化，见 reports/portfolio-20260930.html）；
    #   ② 两条路径的 score **量纲不同**（低吸 score 与强势股 score 是两套打分），
    #      混在一个 sort key 里比较本身就不成立。
    #   `candidate_score` 字段保留在结果中，仅作解释信息。
    #
    # ★ 同时移除 `rr_ratio` 作为排序键（2026-09-30 二次修正）。旧写法是
    #   `sort(key=lambda x: (-x["rr_ratio"], x["ts_code"]))`，与 `brief()` 里
    #   「不要用 rr_ratio」的声明**自相矛盾**，且 rr 是高波动股的副产物：
    #   止损越远 rr 越大，而止损远恰恰是风险更大的那些标的。
    #   现按止损距离升序 —— 这是**资金效率**的排序（止损近的同样 1% 账户风险
    #   能放下更大仓位），不是收益预测，不要读成"排名越前越会涨"。
    # ★ 2026-11-17：同一只票可能在一个题材入选、在另一个题材落选（多题材名）。
    #   观察池按代码去重，避免同一票同时出现在“推荐”和“观察”；但把
    #   “还在哪些不可买题材里出现”保留到推荐行，供人工判断。
    _buy_codes = {str(x.get("ts_code")) for x in out["buy_recommendations"]}
    _watch_extra: dict[str, list[dict]] = {}
    for _w in out["watch_only"]:
        _c = str(_w.get("ts_code") or "")
        if _c and _c in _buy_codes:
            _watch_extra.setdefault(_c, []).append({
                "theme": _w.get("theme", ""),
                "stage": _w.get("theme_stage") or _w.get("stage_cn") or "",
                "why": _w.get("watch_reason") or _w.get("reason") or "",
                "blocked_layer": _w.get("buy_blocked_layer", ""),
            })
    out["watch_only"] = [x for x in out["watch_only"]
                         if not x.get("ts_code") or str(x.get("ts_code")) not in _buy_codes]
    for _rec in out["buy_recommendations"]:
        _extra = _watch_extra.get(str(_rec.get("ts_code")))
        if _extra:
            _rec["also_in_nonbuyable_themes"] = _extra
    out["buy_recommendations"].sort(
        key=lambda x: (x["metrics"].get("risk_pct", 0.0), x["ts_code"]))

    # ★ 跨题材去重（2026-09-30 补）。
    #   同一只票可能同时出现在两个题材里（如 002074 同时在「电池」与「固态电池」），
    #   上面 `seen` 只在**单题材内**去重，所以扁平清单里会出现两条一模一样的建议。
    #   对逐题材查看无害，但 `buy_recommendations` 是**照着下单用的清单** ——
    #   重复条目会让人重复下单。此处按 ts_code 去重，并把归属题材合并展示。
    dedup: dict[str, dict] = {}
    for it in out["buy_recommendations"]:
        k = it["ts_code"]
        if k in dedup:
            ths = dedup[k]["theme"].split("/")
            if it["theme"] not in ths:
                dedup[k]["theme"] = "/".join(ths + [it["theme"]])
            continue
        dedup[k] = it
    out["buy_recommendations"] = sorted(
        dedup.values(), key=lambda x: (x["metrics"].get("risk_pct", 0.0), x["ts_code"]))
    # ★ 2026-11-13 专家建议：把“层”显式化。原来只有一个总数 0，无法判断
    #   是题材闸门、阶段、还是风险预算把候选挡掉。这里输出可直接核对的漏斗。
    if gate_blocked:
        binding = "theme_gate"
    elif stage_blocked:
        binding = "theme_stage"
    elif data_missing:
        binding = "theme_data_missing"
    elif unbound:
        binding = "theme_unbound"
    elif not out["buy_recommendations"]:
        binding = "risk_budget_or_no_candidate"
    else:
        binding = "ok"
    out["funnel"] = {
        "themes": len(themes),
        "theme_gate_blocked": gate_blocked,
        "theme_stage_blocked": stage_blocked,
        "theme_data_missing": data_missing,
        "theme_unbound": unbound,
        "picks": sum(len(b.get("picks") or []) for b in out["themes"].values()),
        "buy_recommendations": len(out["buy_recommendations"]),
        "watch_only": len(out["watch_only"]),
        "binding_layer": binding,
    }
    return out


def brief(r: dict) -> str:
    """终端摘要：逐题材的梯队/阶段/候选 + 可下单清单 + 风控结论（人读排版）。"""
    lines = [f"\n{'='*66}",
             f"板块初期选股 + 买卖点方案   基准日 {r['date']}",
             f"{'='*66}"]
    _f = r.get("funnel") or {}
    if _f:
        lines.append(
            f"漏斗：题材 {_f.get('themes', 0)} → 闸门拦 {_f.get('theme_gate_blocked', 0)} / "
            f"阶段拦 {_f.get('theme_stage_blocked', 0)} / "
            f"数据缺失 {_f.get('theme_data_missing', 0)} / "
            f"未绑定 {_f.get('theme_unbound', 0)} → "
            f"候选 {_f.get('picks', 0)} → 可下单 {_f.get('buy_recommendations', 0)}"
            f"（绑定层：{_f.get('binding_layer', '?')}）")
    for th, b in r["themes"].items():
        m = b["metrics"]
        src_tag = b.get("theme_source", "?")
        route = b.get("confirm_route", "?")
        news_tag = ""
        if b.get("news_count"):
            news_tag = f" 消息{b['news_count']}条/强{b.get('news_strong',0)}"
        lines.append(
            f"\n【{th}】{b['stage_cn']}  置信度{b['confidence']}  "
            f"涨停{m.get('limit_count',0)}家/最高{m.get('max_boards',0)}板/"
            f"量比{m.get('vol_ratio_5v20',0)}  ┃ 可买:{'是' if b['buy_allowed'] else '否'}"
            f"  ⟨来源:{src_tag} / 路径:{route}{news_tag}⟩")
        for e in b["evidence"]:
            lines.append(f"   · {e}")
        # 政策依据：按语义标签分条列出（能说明「凭什么归到这个题材」）
        for lab, ss in (b.get("news_by_label") or {}).items():
            if ss:
                lines.append(f"   ○ [{lab}] {ss[0]}")
        if b.get("note"):
            lines.append(f"   ⚠ {b['note']}")
        for p in b["picks"]:
            flag = "✔可执行" if p["feasible"] else "✗不建议"
            lines.append(
                f"   {flag} {p['name']}({p['ts_code']}) 现价{p['last_close']}  "
                f"买入 {p['buy_low']}~{p['buy_high']}  止损 {p['stop_loss']}  "
                f"止盈 {p['take_profit_1']}/{p['take_profit_2']}  "
                f"盈亏比 {p['rr_ratio']}")
        if b.get("note"):
            lines.append(f"   ⚠ {b['note']}")

    lines.append(f"\n{'—'*66}")
    lines.append("★ 清单顺序与推荐强度无关：低吸候选由确定性抽样取出，按代码升序排列；")
    lines.append("  candidate_score 只是「为什么出现在这里」的解释标签，不参与选择 ——")
    lines.append("  组合层回测已证实用它排序取 Top 是负增量（见 reports/portfolio-*.html）。")
    lines.append("  判断优先级请用 feasible（是否可下单）与 metrics 里的 risk_pct /")
    lines.append("  reward_pct（止损距离 / 止盈距离），**不要用 rr_ratio 或候选分** ——")
    lines.append("  挂单口径回测实测胜率随 rr 单调下降（rr∈[1.0,1.5) 胜率 52.9%，rr≥3.0 仅 33.2%），")
    lines.append("  旧的 rr≥2.0 闸门恰好拦掉了表现最好的那一档（占样本 73%）。")
    lines.append(f"可执行买入建议 {len(r['buy_recommendations'])} 条 / "
                 f"观望 {len(r['watch_only'])} 条")
    if not r["buy_recommendations"]:
        lines.append("★ 当前没有任何标的满足「题材阶段可买」+「风险预算可承受」——"
                     "这本身就是有效的风控结论。")
    return "\n".join(lines)


def main() -> int:
    """CLI：底层选股引擎（`pick` 内部调用它；单独跑用于排障/复现，**不是**第二套推荐）。

    `--themes` 不传时自动解析（涨停梯队 ∪ 政策/利好消息）。
    """
    sys.stdout.reconfigure(encoding="utf-8")
    import argparse
    ap = argparse.ArgumentParser()
    # ★ 默认值不再是硬编码日期 —— 见 config.settings.resolve_trade_date 的说明。
    #   不传 --date 时会自动取「最近已完成交易日」，并在 stderr 打印来源。
    ap.add_argument("--date", default=None,
                    help="目标交易日 YYYYMMDD；不传则自动取最近已完成交易日")
    ap.add_argument("--themes", default=None,
                    help="逗号分隔的题材。**不传时自动解析**：涨停梯队 ∪ 政策/利好消息")
    ap.add_argument("--theme-source", default="both", choices=["both", "news", "ladder"],
                    help="题材来源：both=ladder∪消息（默认）/ news=只要政策消息 / ladder=只要涨停梯队")
    ap.add_argument("--news-top", type=int, default=5, help="消息题材最多取几个（默认 5）")
    ap.add_argument("--no-limit-confirm", action="store_true",
                    help="★【全放开】取消「题材必须有涨停」这一确认闸门（用户 2026-11-02 请求）。"
                         "**未经验证的激进路径，默认关闭**。与 --strong-relax 的区别："
                         "后者只放行「消息-强信号」，本开关对**所有**题材生效（含梯队题材、弱信号）。"
                         "证据现状：样本外 A/B（2026-10-01，241 交易日）显示放宽 min_limit "
                         "**没有正增量**（6 配置 4 正 2 负、无单调性）；且 2026-11-02 的"
                         "「开盘价买 + 4%% 止盈 + 无止损」回测本身已跑输线上口径 31.7pp ⇒ "
                         "两个放宽叠加前请先各自留一组对照。")
    ap.add_argument("--strong-relax", action="store_true",
                    help="★ 启用「政策强信号放行」（不等涨停）—— **未经验证的激进路径**，"
                         "默认关闭。样本外 A/B 回测（2026-10-01，241 交易日）显示消息驱动"
                         "放宽 min_limit **没有正增量**（6 配置 4 正 2 负、无单调性）。"
                         "仅在明确要做该实验时手动开启。")
    ap.add_argument("--ladder-single", action="store_true",
                    help="★ 恢复旧行为：梯队题材只取每个组的**第一个**题材名（一股一题材）。"
                         "默认已是「一股多题材」（展开复合题材名）。保留本开关用于复现/A-B。")
    ap.add_argument("--no-verify-news", action="store_true",
                    help="★ 关闭消息题材的**固定绑定校验**（默认开启）。"
                         "关闭后题材名不再核对是否绑定到 A 股同花顺指数 —— 仅排障用。")
    ap.add_argument("--top", type=int, default=3)
    ap.add_argument("--force-refreeze", action="store_true",
                    help="强制改写已封存（跨日）交易日的选题结果（默认拒绝）")
    args = ap.parse_args()

    date, src = resolve_trade_date(args.date)
    print(f"[theme_pick] 目标交易日 {date}（{src}）", file=sys.stderr)

    if args.themes:
        themes = [t.strip() for t in args.themes.split(",") if t.strip()]
        theme_meta = {"source": "外部传入", "by_theme": {}}
        print(f"[theme_pick] 题材来源：命令行显式传入（{len(themes)} 个）", file=sys.stderr)
    else:
        themes, theme_meta = resolve_themes(
            date, source=args.theme_source, news_top=args.news_top,
            ladder_multi=not args.ladder_single,
            verify_news=not args.no_verify_news)
        print(f"[theme_pick] 题材来源：自动解析（{args.theme_source}）"
              f" ladder={len(theme_meta.get('ladder_themes', []))} "
              f"news={len(theme_meta.get('news_themes', []))} "
              f"→ 合计 {len(themes)} 个", file=sys.stderr)
        for t in themes:
            m = (theme_meta.get("by_theme") or {}).get(t, {})
            print(f"    · {t:14s} [{m.get('source','?'):4s}/{m.get('route','?'):8s}]"
                  f" 消息{m.get('news_count',0)}条(强{m.get('news_strong',0)})",
                  file=sys.stderr)
        if not themes:
            print("[theme_pick] ✗ 无可处理题材：涨停梯队与政策消息都没给出题材。\n"
                  "    可能原因：① ladder 未生成；② news 未抓取或当天无够格政策消息。\n"
                  "    修法：先跑 quant.limit_up.engine 与 quant.news.pipeline，"
                  "或用 --themes 显式指定。", file=sys.stderr)
            return 2

    r = run(date, themes, top_candidates=args.top, theme_meta=theme_meta,
            strong_relax=args.strong_relax,
            no_limit_confirm=args.no_limit_confirm)
    txt = brief(r)
    print(txt, file=sys.stderr)

    p = REPORT_DIR / f"theme_pick_{date}.json"
    # ★ 内容冻结（2026-10-03）：跨日的选题结果不许被重跑静默改写。
    #   实测 20260930 的 theme_pick 被后来的重跑从「13 只/6 题材」改成了
    #   「14 只/6 题材」且题材集合都变了，连带 playbook 一起漂移。
    st, det = frozen_write_json(p, r, label="theme_pick", artifact_date=date,
                                force=args.force_refreeze)
    if st in REFUSED_STATUSES:
        print(f"\n[theme_pick] ⚠ 未更新 {p.name}（{st}）—— 已保留旧文件；"
              f"确要改写请加 --force-refreeze", file=sys.stderr)
    print(json.dumps(r, ensure_ascii=False, indent=2))
    print(f"\n[theme_pick] → {p}（{st}）", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
