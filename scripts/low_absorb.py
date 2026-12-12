#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""板块「初期低吸」候选人 —— 买还没涨停的，而不是追已经涨停的。

实证依据（2026-09-30 实测，房地产板块 12 个启动日）
  A 追涨停（启动日买涨停股，持有5日）：n=44  均值-4.21%  胜率25.0%
  B 低吸放量（启动日买未涨停放量股，持有5日）：n=50  均值-2.03%  胜率36.0%
  → 低吸组显著优于追涨组（均值差 +2.18pct，胜率 +11pct）

选股条件（全部可量化）
  1. 属于处于「启动期/发酵期」的题材
  2. 当日**未涨停**（涨幅在 -1% ~ +7% 之间，留出空间）
  3. 放量：成交额 >= 5 日均额的 1.2 倍
  4. 换手健康：2% ~ 15%（过低无关注，过高是游资）
  5. 站上 MA20 或距 MA20 不超过 -3%（趋势未破坏或刚转好）
  6. 流通市值 30 亿以上（避免被小盘控盘）
  7. 主板非 ST

★ 关于「取哪几只」（2026-09-30 重大变更）
----------------------------------------
本模块原先按 `score` 降序取前 `top_n` 只。**该做法已废弃**，依据：

  1. P1 回测（`reports/p1-low-absorb-20260930.html`）：线上打分排序组 B2T vs 同规则
     不排序组 B2，Welch t = **+1.43**，**无增量**。
  2. 组合层回测（`reports/portfolio-20260930.html`）：把「按分数取 Top-N」放到
     全局 Top-N 尺度上测，**3 个候选源 × 3 个 N 全部为负，且随集中度单调恶化**
     （B0 Top5 −0.984pp / Top10 −0.977pp / Top20 −0.732pp）。
     原因：打分由「放量倍数 / 涨幅位置 / 成交额 / 换手 / 距 MA20」构成，
     **全是"已发生过的强势"的度量，在 5 日尺度上是反转信号**。

现在改为 `quant.screen.sampling.stable_sample` 确定性抽样取票 ——
**与 `scripts/backtest_ab_tx.py` 里被验证有效的 B2 组取票方式完全一致**
（`for c in _stable_sample(cand2, per_theme_cap)`）。

`score` 字段**保留但仅作解释标签**（说明"为什么这只票出现在结果里"），
**不再参与选择**。`candidates` 按 ts_code 升序返回，便于人工核对与 diff。
"""
from __future__ import annotations
import json, sys
import math
import statistics
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from config.settings import DATA_DIR, resolve_trade_date  # noqa: E402
from config.strategy import MAX_MOM20_PCT, MIN_PRICE_YUAN  # noqa: E402
from quant.screen.candidate import price_floor_ok  # noqa: E402
from datahub.daily_history import load_history  # noqa: E402
from datahub.freeze import REFUSED_STATUSES, frozen_write_json  # noqa: E402
from quant.limit_up.theme_ctx import build as build_ctx  # noqa: E402
import quant.screen.selector as SEL  # noqa: E402
# ★ 下面三个名字是**回滚钩子**，不是死代码（2026-11-14 标注）：
#   - SELECT_MODE 改成 SELECTOR_CALM / SELECTOR_RANDOM 即可一行退回旧选择器（见上文「回滚」）；
#   - stable_sample 是 SEL.select(mode=SELECTOR_RANDOM) 的底层实现，留作对照，
#     且 selftest 有源码锁断言它仍在（防「取样口径被悄悄换掉」）。
from quant.screen.sampling import stable_sample  # noqa: E402,F401
from quant.screen.selector import (SELECTOR_CALM, SELECTOR_RANDOM,  # noqa: E402,F401
                                   SELECTOR_SMALL)

# 取票方式（2026-10-21 定稿：**切换为 small**）。
#
# ★ 为什么这次可以上线（与 `calm` 的区别）：
#   标签从「T+1 开盘 + 固定持有」换成**与下单一致的挂单逐笔模拟**后，
#   `lnamt20` / `lncirc` 的价差从 −0.30pp 变成 **−4.28 / −4.14pp**（差 14 倍）。
#   `small` = 成交额 + 流通盘双低，IS/OOS **单笔均值双显著**：
#       IS  +12.554% vs 随机 9.345%（t=+11.2）
#       OOS  +5.012% vs 随机 3.018%（t=+3.45）
#   容量：选中票 ADV 中位 1.47 亿（全候选 3.10 亿）⇒ 盈亏平衡 ≈ **4,242 万**
#   ⇒ 对 ≤3,000 万的个人账户不构成约束。
#
# ⚠️ 它**不改变「该不该买」**：OOS 段整策略仍是亏的（small −1.89%、随机 −10.79%），
#   只是少亏 9pp。环境/仓位开关（由用户自行安排）比选股更重要。
# ⚠️ 回滚：改回 `SELECTOR_RANDOM` 一行即退；`small_select` 缺特征时也会自动退回随机。
# 完整证据见 旧版 README §22.14~22.15 与 reports/selector-alpha-20261020.html。
SELECT_MODE = SELECTOR_SMALL

LEVEL_DIR = DATA_DIR / "levels"
LEVEL_DIR.mkdir(parents=True, exist_ok=True)


def _pro():
    """取带限流的 pro（延迟导入）。线上与回测共用本模块，取数必须走限流器。"""
    from datahub.rate_limit import get_pro
    return get_pro()


# ★ 2026-11-03/04：A 股日内成交量**累计占比曲线**（U 型）。
#   经验分布（开盘放量最猛、午间清淡、尾盘再度放大）：
#     09:30-10:00 18% ｜ 10:00-10:30 11% ｜ 10:30-11:00 9% ｜ 11:00-11:30 8%
#     13:00-13:30  9% ｜ 13:30-14:00  9% ｜ 14:00-14:30 11% ｜ 14:30-15:00 25%
#   用途：把「部分日成交额/换手率」折算成**全天口径**，与收盘数据同量纲。
#   为什么不按线性时长：线性等于假设成交均匀，**早盘会严重高估**（实测 10:09 线性给
#   ×6.15、U 型给 ×4.7），导致早盘量比虚高、名单在 75 分钟内 6 只换到 3 只且零重叠。
_VOL_CURVE = [
    (9 * 60 + 30, 0.00),
    (10 * 60, 0.18),
    (10 * 60 + 30, 0.29),
    (11 * 60, 0.38),
    (11 * 60 + 30, 0.46),
    (13 * 60, 0.46),          # 午休不累积
    (13 * 60 + 30, 0.55),
    (14 * 60, 0.64),
    (14 * 60 + 30, 0.75),
    (15 * 60, 1.00),
]


def _elapsed_ratio(now: datetime | None = None) -> float:
    """日内**成交量累计占比**（0~1），按 U 型经验曲线插值。

    ★ 2026-11-03：盘中用「部分日成交额」直接比「前 5 日全天均额」会系统性低估
      （实测分众传媒 10:42：0.43x vs 折算后 1.29x，阈值 1.2 ⇒ 被误判"未放量"），
      导致**盘中低吸池被打空、全部落到强势股路径 ⇒ 可下单恒为 0**。
    ★ 2026-11-04：改用 U 型曲线后仍保留同一接口（返回累计占比），
      只是"时间→占比"的映射从线性换成经验曲线，早盘不再虚高。
    """
    t = now or datetime.now()
    cur = t.hour * 60 + t.minute
    if cur <= _VOL_CURVE[0][0]:
        return 0.0
    if cur >= _VOL_CURVE[-1][0]:
        return 1.0
    for (m0, v0), (m1, v1) in zip(_VOL_CURVE, _VOL_CURVE[1:]):
        if m0 <= cur <= m1:
            if m1 == m0:
                return v1
            return v0 + (v1 - v0) * (cur - m0) / (m1 - m0)
    return 1.0


def adjusted_closes(rows: list[dict]) -> list[float]:
    """用 close/pre_close 链式复权，并把末端缩放到最新收盘。

    目的：MA20 / 20 日涨幅不再被分红除权造成的价格跳空污染。
    若 pre_close 缺失，则退化为原始收盘（不静默造假）。
    """
    raw = [float(r["close"]) for r in rows]
    if not raw:
        return []
    adj, last, prev_close = [], None, None
    for r in rows:
        c = float(r["close"])
        pc_raw = r.get("pre_close")
        pc = float(pc_raw) if pc_raw else (prev_close or c)
        last = c if last is None else last * c / pc
        adj.append(last)
        prev_close = c
    if adj[-1] > 0 and raw[-1] > 0:
        scale = raw[-1] / adj[-1]
        return [x * scale for x in adj]
    return raw


def find_low_absorb(theme: str, date: str, top_n: int = 5,
                    ths_code: str | None = None) -> dict:
    """题材内低吸候选。

    ★ 题材上下文与个股日线统一走 theme_ctx / daily_history：
      原先每只成分股一次 pro.daily(ts_code=...)，与 quant.screen.candidate 各拉一遍。
    ★ 2026-10-13：`ths_code` 非空时直接用该指数（不再子串匹配），保证与
      `classify` / `screen` 落在**同一个**指数上（题材名 → 指数只解析一次）。
    """
    pro = _pro()

    ctx = build_ctx(pro, theme, date, ths_code)
    if ctx.error == "no_index":
        return {"theme": theme, "error": "题材未匹配", "candidates": []}
    if ctx.error == "no_members":
        return {"theme": theme, "error": "无成分股", "candidates": []}

    ths_name = ctx.ths_name
    m = ctx.m
    limit_codes = ctx.limit_codes

    start60 = (datetime.strptime(date, "%Y%m%d") - timedelta(days=130)).strftime("%Y%m%d")
    hist_map = load_history(pro, [str(c) for c in m["ts_code"]], start60, date)
    out, blocked = [], []
    # ★ 2026-11-03（盘中口径归一）：`date == 今天` 即盘中（当日 bar 未完成）。
    #   成交额 / 换手率 / 量比都是**日累计量**，盘中只累积了一部分；
    #   直接拿去比"全天阈值"必然被低估（实测 10:42 分众量比 0.43x vs 折算 1.29x）。
    #   折算成全天口径后，盘中与盘前/收盘是**同一套策略**，差别只在数据新鲜度。
    _is_intraday = str(date) == datetime.now().strftime("%Y%m%d")
    _r = _elapsed_ratio() if _is_intraday else 1.0
    _scale = (1.0 / max(_r, 0.10)) if _is_intraday else 1.0   # 开盘前 30 分钟才折算，避免除暴
    _peer_pcts = []
    for _, _pr in m.iterrows():
        try:
            _peer_pcts.append(float(_pr.get("pct_chg") or 0))
        except (TypeError, ValueError):
            continue
    _peer_med = statistics.median(_peer_pcts) if _peer_pcts else 0.0
    for _, row in m.iterrows():
        code = str(row["ts_code"])
        pct = float(row.get("pct_chg") or 0)
        amt_yi = float(row.get("amount") or 0) / 1e5
        amt_eff = amt_yi * _scale          # 全天口径（盘中折算）
        circ_yi = float(row.get("circ_mv") or 0) / 1e4
        tor = float(row.get("turnover_rate") or 0)
        tor_eff = tor * _scale             # 全天口径（盘中折算）

        # 条件 0（2026-11-24 硬规则）：价格下限 —— 面值退市 / tick 失真 / 流动性陷阱
        _px = float(row.get("close") or 0)
        if _px and not price_floor_ok(_px):
            blocked.append({"code": code,
                            "why": f"收盘价{_px:.2f}元低于{MIN_PRICE_YUAN:.1f}元（面值/退市风险）"})
            continue
        # 条件 2：未涨停
        if code in limit_codes:
            blocked.append({"code": code, "why": "当日涨停（属追涨，非低吸）"})
            continue
        if pct < -1 or pct > 7:
            blocked.append({"code": code, "why": f"涨幅{pct:.1f}%不在低吸区间(-1~7%)"})
            continue
        # 条件 6
        if circ_yi < 30:
            blocked.append({"code": code, "why": f"流通盘{circ_yi:.0f}亿偏小"})
            continue
        if amt_eff < 2:
            blocked.append({"code": code, "why": f"折算成交{amt_eff:.1f}亿过低"
                                                  f"（原始{amt_yi:.1f}亿×{_scale:.1f}）"})
            continue

        # 放量与均线（批量取数层，已按 trade_date 升序）
        rows_h = hist_map.get(code, [])
        amts = [float(r["amount"]) for r in rows_h]
        closes = [float(r["close"]) for r in rows_h]
        if len(closes) < 21:
            continue
        # ★ 2026-11-13 专家建议：MA20 / 20日涨幅改用**复权价链**，避免除权日
        #   把“分红除权”误判成“跌破均线/大涨”。复权链末端缩放到最新收盘，
        #   保证 dist_ma20 与现价同尺度。
        adj = adjusted_closes(rows_h)
        if len(adj) != len(closes):
            adj = closes
        amt5_prev = sum(amts[-6:-1]) / 5 if len(amts) >= 6 else 0
        vol_ratio = amt_eff / (amt5_prev / 1e5) if amt5_prev else 0
        # 条件 3
        if vol_ratio < 1.2:
            blocked.append({"code": code, "why": f"未放量({vol_ratio:.2f}x)"})
            continue
        # 条件 4
        if not (2 <= tor_eff <= 15):
            blocked.append({"code": code, "why": f"折算换手{tor_eff:.1f}%不健康（原始{tor:.1f}%）"})
            continue
        # ★ 2026-11-03：MA20 只取**已完成 bar**。盘中当日 bar 未完成，若把它算进均线，
        #   均线会被现价自己拉过去 ⇒ "距 MA20" 系统性偏乐观。此处剔除当日 bar，
        #   现价仍用实时（closes[-1] 在盘中即实时合成价），与盘前同一口径。
        _closes_ma = adj[:-1] if _is_intraday else adj
        if len(_closes_ma) < 20:
            continue
        ma20 = sum(_closes_ma[-20:]) / 20
        last = closes[-1]
        dist_ma20 = (last / ma20 - 1) * 100
        mom20 = (last / adj[-21] - 1) * 100 if len(adj) >= 21 else None
        mom3 = (closes[-1] / closes[-4] - 1) * 100 if len(closes) >= 4 else None
        ret5 = (closes[-1] / closes[-6] - 1) * 100 if len(closes) >= 6 else None
        last_row = rows_h[-1]
        try:
            _hi = float(last_row.get("high") or 0); _lo = float(last_row.get("low") or 0)
            close_pos = ((last - _lo) / (_hi - _lo)) if _hi > _lo else None
        except (TypeError, ValueError):
            close_pos = None
        try:
            _op = float(row.get("open") or 0); _pc = float(row.get("pre_close") or 0)
            gap = ((_op / _pc - 1) * 100) if _op > 0 and _pc > 0 else None
        except (TypeError, ValueError):
            gap = None
        # ★ 2026-11-13：不追涨 —— 20 日已涨超 20% 的票不再作为低吸候选。
        #   回测（chase_filter_test）显示 mom20<=20% 把 2026 折从 -5.6% 拉到 +22.2%。
        if mom20 is not None and mom20 > MAX_MOM20_PCT:
            blocked.append({"code": code, "why": f"20日涨幅{mom20:.1f}%超{MAX_MOM20_PCT:.0f}%（追涨）"})
            continue
        # 条件 5
        if dist_ma20 < -3:
            blocked.append({"code": code, "why": f"距MA20 {dist_ma20:.1f}%（趋势已破）"})
            continue

        score = 0.0
        tags = []
        # 放量倍数（核心）
        if vol_ratio >= 2.0:
            score += 3.0; tags.append(f"显著放量{vol_ratio:.1f}x")
        elif vol_ratio >= 1.5:
            score += 2.2; tags.append(f"放量{vol_ratio:.1f}x")
        else:
            score += 1.2; tags.append(f"温和放量{vol_ratio:.1f}x")
        # 涨幅位置（越低越好，留空间）
        if -1 <= pct <= 3:
            score += 2.0; tags.append("尚未拉升(空间足)")
        elif 3 < pct <= 5:
            score += 1.2; tags.append("温和上涨")
        else:
            score += 0.5; tags.append("已有涨幅(次日需谨慎)")
        # 成交容量
        if amt_yi >= 20:
            score += 1.5; tags.append("成交>20亿")
        elif amt_yi >= 10:
            score += 1.0; tags.append("成交>10亿")
        elif amt_yi >= 5:
            score += 0.5
        # 换手
        if 3 <= tor <= 10:
            score += 1.2; tags.append("换手健康")
        elif tor <= 15:
            score += 0.6
        # 均线
        if dist_ma20 >= 0:
            score += 1.0; tags.append("站上MA20")
        else:
            score += 0.3; tags.append(f"贴近MA20({dist_ma20:.1f}%)")
        # 流通盘
        if circ_yi >= 200:
            score += 0.8; tags.append("大盘股")
        elif circ_yi >= 100:
            score += 0.5

        # ★ 取票特征（2026-10-20）：与 quant/screen/selector.py 同一实现。
        #   `closes` 已按 trade_date 升序，直接喂。
        ft = SEL.calm_features(adj)
        out.append({
            "ts_code": code, "name": ctx.name_of(code), "theme": ths_name,
            "score": round(score, 2), "reason": "、".join(tags), "tags": tags,
            "metrics": {"pct_chg": round(pct, 2), "amount_yi": round(amt_yi, 2),
                        # Ridge 超额模型的 lnamt 必须是真正 20 日均额（不含当日），
                        # 不能再用当日 amount 冒充（2026-11-07 审计发现）。
                        "amount20_yi": round(sum(amts[-21:-1]) / 20 / 1e5, 4)
                                       if len(amts) >= 21 else None,
                        "circ_mv_yi": round(circ_yi, 1), "turnover": round(tor, 2),
                        "vol_ratio": round(vol_ratio, 2),
                        "ma20": round(ma20, 2), "dist_ma20_pct": round(dist_ma20, 2),
                        "mom20": (round(mom20, 2) if mom20 is not None else None),
                        "mom3": (round(mom3, 2) if mom3 is not None else None),
                        "ret5": (round(ret5, 2) if ret5 is not None else None),
                        "close_pos": (round(close_pos, 4) if close_pos is not None else None),
                        "gap": (round(gap, 2) if gap is not None else None),
                        "rel_pct": round(pct - _peer_med, 2),
                        "close": round(last, 2),
                        "vol20": (round(ft["vol20"], 5) if ft else None),
                        "bias20": (round(ft["bias20"], 5) if ft else None)},
        })
    # ★ 2026-11-13：按原因聚合阻塞数（原来只给 blocked_sample 前 5 条，
    #   无法回答“到底是哪条条件把候选挡掉最多”）。
    def _reason_key(why: str) -> str:
        for k in ("当日涨停", "涨幅", "流通盘", "折算成交", "未放量", "折算换手",
                  "20日涨幅", "距MA20"):
            if why.startswith(k):
                return k
        return why[:8]
    blocked_by_reason = dict(Counter(_reason_key(x.get("why", "")) for x in blocked))

    # ★ 取票（2026-10-20 变更）：calm = 组内「低波动 + 贴近 MA20」。
    #   旧口径稳定抽样仍保留为 SELECT_MODE 回退，见 quant/screen/selector.py。
    #   **`score` 依然不参与选择** —— 它是解释标签，且实测为负增量。
    qualified = sorted(c["ts_code"] for c in out)
    # ★★ 2026-10-21：**取票特征必须与 `selector` 需要的字段对齐**。
    #   此前只传了 vol20/bias20 ⇒ 切到 `small` 后 `lnamt20`/`lncirc` 全是 None，
    #   `small_select` 找不到特征 → **静默退回随机抽样**，而产物里 `selection`
    #   仍写着 "small"。实测 20261020 低空经济返回的 3 只按成交额乱序（13.0/7.1/2.7 亿），
    #   就是退回随机的表现。这类「配置生效了但特征没接上」的错不会报错，只会给错结果。
    #   ⇒ 已加 selftest 断言：线上源码必须含这两个键。
    cands = []
    for c in out:
        _m = c["metrics"]
        _amt_yi = float(_m.get("amount_yi") or 0.0)
        _circ = float(_m.get("circ_mv_yi") or 0.0)
        cands.append({"code": c["ts_code"],
                      "vol20": _m.get("vol20"),
                      "bias20": _m.get("bias20"),
                      # 与回测同定义：ln(20 日均额)，单位对齐后仅差常数（组内排序不受影响）
                      "lnamt20": (math.log(_amt_yi * 1e5 + 1.0)
                                  if _amt_yi > 0 else None),
                      "lncirc": (math.log(_circ) if _circ > 0 else None)})
    ordered = SEL.select(cands, top_n, mode=SELECT_MODE)
    rank = {code: i for i, code in enumerate(ordered)}
    out = sorted((c for c in out if c["ts_code"] in rank),
                 key=lambda c: (rank[c["ts_code"]], c["ts_code"]))
    for c in out:
        c["sel_rank"] = rank[c["ts_code"]]      # 0 = 组内最优
        c["selection"] = SELECT_MODE            # ★ 逐条带上，供下游/报告审计
    return {
        "theme": theme, "matched_index": {"code": ctx.ths_code, "name": ths_name},
        "date": date, "candidates": out,
        "total_qualified": len(qualified),
        "selection": SELECT_MODE,           # 取票方式，便于审计与 diff
        "score_used_for_selection": False,  # 显式声明：score 不参与选择
        "blocked_count": len(blocked), "blocked_sample": blocked[:5],
        "blocked_by_reason": blocked_by_reason,
        # ★ 2026-11-13 专家建议：显式声明量比口径（成交额/前5日均额），
        #   避免与 Tushare daily_basic.volume_ratio（成交量口径）混用。
        "vol_ratio_basis": "amount_5d",
        "condition_roles": {
            "pct_chg": "alpha_filter", "amount": "liquidity",
            "turnover": "liquidity", "circ_mv": "capacity",
            "vol_ratio": "liquidity_attention", "dist_ma20": "trend",
            "mom20": "risk_overlay",
        },
        "total_scanned": len(m),
    }


def main() -> int:
    """CLI：低吸候选器（七条硬门槛），落 `data/levels/low_absorb_<date>.json`。

    ★ 这是**线上与回测共用**的同一份规则实现 —— 改这里等于同时改两边，
      必须配回测复核，不能只跑一次线上看结果。
    """
    sys.stdout.reconfigure(encoding="utf-8")
    import argparse
    ap = argparse.ArgumentParser()
    # ★ 默认值不再是硬编码日期，见 config.settings.resolve_trade_date。
    ap.add_argument("--date", default=None,
                    help="目标交易日 YYYYMMDD；不传则自动取最近已完成交易日")
    ap.add_argument("--themes", required=True)
    ap.add_argument("--top", type=int, default=5,
                    help="抽样取票数量（★ 不是「按分数取前 N」，见模块 docstring）")
    args = ap.parse_args()
    date, src = resolve_trade_date(args.date)
    print(f"[low_absorb] 目标交易日 {date}（{src}）", file=sys.stderr)
    o = {}
    for th in [t.strip() for t in args.themes.split(",")]:
        o[th] = find_low_absorb(th, date, args.top)
        print(f"\n===== {th} 低吸候选 =====", file=sys.stderr)
        print(f"  合格 {o[th].get('total_qualified', 0)} 只 → 抽样 {len(o[th]['candidates'])} 只"
              f"（score 仅作解释标签，不参与选择）", file=sys.stderr)
        for c in o[th]["candidates"]:
            print(f"  {c['score']:5.1f} {c['name']:8s} {c['reason']}", file=sys.stderr)
    p = LEVEL_DIR / f"low_absorb_{date}.json"
    # ★ P1-2（2026-10-04）：接入内容冻结。
    _st, _det = frozen_write_json(p, o, label="low_absorb", artifact_date=date)
    if _st in REFUSED_STATUSES:
        print(f"[low_absorb] ⚠ 未写入（{_st}）—— 该日候选已封存且内容不同；"
              f"旧内容已保留。确要覆盖请加 QUANT_FREEZE=0 重跑。", file=sys.stderr)
    print(json.dumps(o, ensure_ascii=False, indent=2))
    print(f"\n[low_absorb] → {p}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
