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

from config.settings import DATA_DIR, REPORT_DIR, resolve_trade_date  # noqa: E402
from datahub.freeze import REFUSED_STATUSES, frozen_write_json  # noqa: E402
from quant.limit_up.stage import classify  # noqa: E402
from quant.screen.candidate import screen  # noqa: E402
from quant.screen.levels import plan  # noqa: E402
from quant.screen.intraday import build_plan as build_intraday_plan  # noqa: E402

# ★ 消息驱动（2026-09-30 新增）：题材来源不再只有涨停梯队。
#   用户初衷是「因为政策或利好去触发选股」，此前整条链路只读量价、
#   消息只写不读 ⇒ 政策利好对推荐零影响。现在把消息接进来：
#     ladder（涨停梯队） ∪ 消息（政策/利好） 两类题材来源合并。
from quant.news.theme_map import build_map as build_news_map  # noqa: E402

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


def _ladder_themes(date: str, top: int = 5) -> list[str]:
    """从当日涨停梯队取活跃题材名（原有的题材来源）。"""
    import json as _json
    p = LADDER_DIR / f"ladder_{date}.json"
    if not p.exists():
        return []
    try:
        d = _json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return []
    out = []
    for l in (d.get("ladders") or [])[:top]:
        th = str(l.get("theme") or "").split("、")[0].strip()
        if th and th not in out:
            out.append(th)
    return out


def resolve_themes(date: str, explicit: list[str] | None = None,
                   source: str = "both", news_top: int = 5,
                   ladder_top: int = 5) -> tuple[list[str], dict]:
    """解析当日要处理的题材清单，并标注每个题材的**来源与确认路径**。

    ★ 2026-09-30 改造：这是「政策/利好驱动选股」的入口。

    来源
    ----
    source = "both"    : ladder ∪ 消息（默认，用户定稿）
    source = "news"    : 只要消息题材（纯政策驱动）
    source = "ladder"  : 只要涨停梯队（改造前的旧行为，保留可复现）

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

    nm = build_news_map(date)
    # 消息题材也归一化（防御：若 DOMAIN_MAP 未来写了窄名，这里统一）
    news_themes = [_canon(t) for t in nm.get("themes", {}).keys()]
    # 去重保序（归一化后可能出现重复）
    _seen_n: set[str] = set()
    news_themes = [t for t in news_themes if not (t in _seen_n or _seen_n.add(t))]
    news_lookup = {_canon(k): v for k, v in nm.get("themes", {}).items()}
    strong_themes = {_canon(t) for t in (nm.get("strong_themes") or [])}

    ld_themes = [_canon(t) for t in _ladder_themes(date, top=ladder_top)]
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
            }
    if source in ("both", "ladder"):
        for t in ld_themes:
            if t in meta:
                # ★ 该题材同时有消息与涨停 —— 标注为「双来源」，保留消息路径
                meta[t]["source"] = "消息+涨停梯队"
                continue
            meta[t] = {"source": "涨停梯队", "route": "涨停梯队",
                       "news_count": 0, "news_strong": 0}
            if t not in ordered:
                ordered.append(t)

    # 无任何题材来源时给出诊断（调用方据此决定是否报错）
    diag = {
        "ladder_themes": ld_themes,
        "news_themes": news_themes,
        "news_strong_themes": sorted(strong_themes),
        "news_rows": nm.get("news_file_rows", 0),
        "news_policy_positive": nm.get("policy_positive", 0),
        "news_matched_rows": nm.get("matched_rows", 0),
        "source": source,
    }
    return ordered, {"by_theme": meta, **diag}


def _name_map(pro) -> dict[str, str]:
    try:
        nb = pro.stock_basic(exchange="", list_status="L", fields="ts_code,name")
        return {str(r["ts_code"]): str(r["name"]) for _, r in nb.iterrows()}
    except Exception:  # noqa: BLE001
        return {}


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
        "feasible": pl.feasible,
        "entry_trigger": pl.entry_trigger,
        "exit_trigger": pl.exit_trigger,
        "verdict": pl.verdict,
        "atr_pct": pl.atr_pct,
        "is_limit_up": pl.metrics.get("is_limit_up", False),
        "metrics": pl.metrics,
        "notes": pl.notes,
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
    return item


def run(date: str, themes: list[str], top_candidates: int = 3,
        theme_meta: dict | None = None, strong_relax: bool = False) -> dict:
    from datahub.rate_limit import get_pro
    pro = get_pro()
    nm = _name_map(pro)

    tmeta = (theme_meta or {}).get("by_theme", {}) or {}

    out: dict = {
        "date": date,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "themes": {},
        "buy_recommendations": [],
        "watch_only": [],
        # ★ 题材来源诊断（可回溯「这个题材为什么被处理」）
        "theme_source": {k: v for k, v in (theme_meta or {}).items() if k != "by_theme"},
    }

    for th in themes:
        st = classify(th, date)
        tm = tmeta.get(th, {})
        route = tm.get("route", "涨停梯队")

        # ★★ 分层确认闸门（2026-09-30 用户定稿；2026-10-01 默认值翻转为 fail-closed）
        #   弱信号政策题材 / 涨停梯队题材：仍要求「有资金启动」= 该题材当日有涨停。
        #   强信号政策题材：**默认也要求涨停确认**（fail-closed）。
        #   ⇒ 样本外 A/B 回测（2026-10-01，241 交易日）显示「不等涨停」的放宽
        #      **没有正增量**（Δ 4 正 2 负、无单调性、A/B 都跑输上证）。
        #      放行路径改为**显式 opt-in**（`--strong-relax`），并保持「未经验证」标注。
        has_limit = int((st.metrics or {}).get("limit_count", 0) or 0) > 0
        strong_news = route == "消息-强信号" and strong_relax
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
            gate_note = (f"⚠ 弱信号政策题材但当日无涨停（缺资金确认），"
                         f"按 fail-closed 规则降级为观望")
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
        }

        # 放行条件：stage 可买，或（强政策信号）
        allow = st.buy_allowed or strong_news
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
            la = find_low_absorb(th, date, top_n=top_candidates)
            la_cands = la.get("candidates", [])
            seen = set()
            for c in la_cands:
                code = c["ts_code"]
                seen.add(code)
                pl = plan(code, date, theme=th, name=c.get("name", code))
                blk["picks"].append(
                    _mk_item(c, pl, th, st, "低吸(未涨停放量)", intraday_day=date))
            # 备选：板块内强势股（含涨停身位）
            sc = screen(th, date, top_n=top_candidates)
            for c in sc.get("candidates", []):
                if c["ts_code"] in seen:
                    continue
                pl = plan(c["ts_code"], date, theme=th,
                          name=c.get("name") or nm.get(c["ts_code"], c["ts_code"]))
                blk["picks"].append(
                    _mk_item(c, pl, th, st, "强势股(含涨停身位)", intraday_day=date))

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
            })
        if allow and gate_note:
            blk["note"] = gate_note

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
    return out


def brief(r: dict) -> str:
    lines = [f"\n{'='*66}",
             f"板块初期选股 + 买卖点方案   基准日 {r['date']}",
             f"{'='*66}"]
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
    ap.add_argument("--strong-relax", action="store_true",
                    help="★ 启用「政策强信号放行」（不等涨停）—— **未经验证的激进路径**，"
                         "默认关闭。样本外 A/B 回测（2026-10-01，241 交易日）显示消息驱动"
                         "放宽 min_limit **没有正增量**（6 配置 4 正 2 负、无单调性）。"
                         "仅在明确要做该实验时手动开启。")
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
            date, source=args.theme_source, news_top=args.news_top)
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
            strong_relax=args.strong_relax)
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
