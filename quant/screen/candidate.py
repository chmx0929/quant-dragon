#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""潜力龙头筛查器 —— 龙头战法「选股」层。

浩哥的诉求：「找到潜力龙头**提前买入**，等待行情到来卖出获利」。

提前买入的完整前提（本模块据此设计）
------------------------------------
1. **催化剂**：有政策/事件催化 —— ★ **2026-09-30 已实现（在上游）**。
   实现方式不在本模块内，而在**题材来源层**：
     `quant/news/theme_map.py::build_map`  把政策/利好消息映射成题材名
     `engine/theme_pick.py::resolve_themes` 用「ladder ∪ 消息」决定处理哪些题材
   分层确认：强政策信号（国常会/政治局会议/万亿等）允许不等涨停；
   弱信号政策题材与涨停梯队题材仍要求涨停确认。
   改造前的状态（留档）：`data/news/` 只写不读 —— 移走 news 目录后
   `theme_pick` 输出逐位一致，政策利好对推荐零影响。
   现在：2026-09-30 实测，「购房贴息」政策把「房地产」「银行」推入题材清单，
   其中「银行」是**涨停梯队完全没给出**的（购房贴息直接受益方，但当日尚未涨停）。
2. **题材确认**：该题材已出现涨停（ladder 显示有资金启动）
   —— ⚠️ **强政策信号路径会豁免这一条**（用户 2026-09-30 定稿的分层规则）。
   该豁免**尚未经回测验证**，属激进路径，报告里会显著标注。
3. **身位**：候选**尚未**成为最高板（否则就是追高，不是"提前"）
4. **中军**：题材有中军承接（中军走强 = 题材级别高，可持续）
5. **技术位**：候选站上 MA20（★ 注意：本模块**不把均线当买点触发器**，
   只作为"趋势未破坏"的过滤条件 —— 依据 quant.gate.ma_timing 的实证结论：
   均线上穿本身无前瞻超额（t<0.7），但可作为趋势健康度确认）

⚠ 本模块自身的打分**仍然全是量价指标**（身位/成交额/换手/MA20）。
  消息只影响「处理哪些题材」，不影响「题材内挑哪只票」。
  这是有意的分层：消息定方向，量价定个股。

输出
----
candidates : 候选潜力龙头（按综合分排序）
blocked    : 被排除的标的及原因（可解释性）

用法
----
  python -m quant.screen.candidate --date 20260929 --themes 房地产,PCB
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from config.settings import REPORT_DIR, resolve_trade_date  # noqa: E402
from config.strategy import MIN_PRICE_YUAN  # noqa: E402
from datahub.daily_history import load_history  # noqa: E402
from quant.limit_up.theme_ctx import build as build_ctx  # noqa: E402


def price_floor_ok(px) -> bool:
    """价格下限（2026-11-24 用户定硬规则）：收盘价 < MIN_PRICE_YUAN 一律剔除。

    面值退市（连续 20 个交易日收盘 <1 元）/ 0.01 元最小变动 = 1% 的几何失真 / 流动性陷阱。
    """
    try:
        v = float(px)
    except (TypeError, ValueError):
        return False
    return v >= MIN_PRICE_YUAN


@dataclass
class Candidate:
    """题材内的一个候选标的（筛选阶段的输出单元）。

    `score` 只是**排序标签**，不经检验的打分不可当作选股依据（README 纪律 16）；
    `metrics` 保留计算明细，供报告与排障复算，不参与排序。
    """

    ts_code: str
    name: str
    theme: str
    reason: str = ""              # 入选理由
    tags: list[str] = field(default_factory=list)
    score: float = 0.0
    metrics: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        """浅拷贝成 dict（`metrics`/`tags` 仍是同一对象引用，调用方别原地改）。"""
        return self.__dict__.copy()


def _pro():
    """取带限流的 pro（延迟导入，避免模块 import 时就联网/读 token）。"""
    from datahub.rate_limit import get_pro
    return get_pro()


def ma_at(closes: list[float], window: int) -> float | None:
    """序列末尾 `window` 根的简单均线；根数不足返回 **None**（不许用 0 冒充）。

    ★ 返回 None 而不是 0：0 会让「均线未成形」被当成「价格远高于均线」，
      下游的均线过滤会静默放行。
    """
    if len(closes) < window:
        return None
    return sum(closes[-window:]) / window


def rank_candidates(cands: list["Candidate"]) -> list["Candidate"]:
    """按 `(-score, ts_code)` 排序 —— **唯一 tiebreak**，输出与输入顺序无关。

    README 纪律 7：`score` 已 `round(2)`，并列时若不指定次级键，顺序会随上游
    DataFrame 行序（tushare 返回顺序 / merge・过滤后的次序）漂移 ⇒ 同一输入
    两次运行可能给出不同候选序列。`ts_code` 唯一且稳定，作次级键。
    ★ 抽成独立函数是为了让「打乱输入行序 → 输出逐位不变」可**离线**自检。
    """
    return sorted(cands, key=lambda c: (-c.score, c.ts_code))


def order_blocked(blocked: list[dict]) -> list[dict]:
    """被排除样本按 code 归一 —— 同样是为了 `blocked_sample` 可复现（code 唯一）。"""
    return sorted(blocked, key=lambda d: d["code"])


# 题材关键词 → 可接受的行业关键词（同花顺 concept 指数收录冗余的守卫表）
# ★ 行业词取自 tushare stock_basic.industry 的实际取值（已实测校准）
THEME_INDUSTRY_GUARD: dict[str, tuple[str, ...]] = {
    "固态电池": ("电池", "能源金属", "小金属", "电源设备", "电气设备", "化工",
                 "专用设备", "汽车配件", "元器件", "半导体"),
    "锂电池": ("电池", "能源金属", "小金属", "电源设备", "电气设备", "化工"),
    "PCB": ("元器件", "电子", "半导体", "通信设备", "光学光电子", "化工"),
    "机器人": ("自动化设备", "专用设备", "通用设备", "汽车配件", "元器件",
               "电机", "仪器仪表", "机械", "软件服务"),
    "创新药": ("化学制药", "生物制药", "生物制品", "医疗服务", "中成药", "医药商业",
               "医疗保健", "化学原料"),
    "房地产": ("地产", "园区开发", "房产服务", "房屋建设", "房地产"),
    "地产": ("地产", "园区开发", "房产服务", "房屋建设", "房地产"),
    "军工": ("航天航空", "航空", "船舶", "兵装", "军工", "通用设备",
             "专用设备", "元器件", "通信设备", "化工", "钢铁", "有色金属"),
    "半导体": ("半导体", "元器件", "电子", "光学光电子", "专用设备", "化工"),
    "人工智能": ("计算机", "软件服务", "IT设备", "通信设备", "元器件", "半导体",
                 "传媒娱乐", "互联网"),
    "新能源汽车": ("汽车整车", "汽车配件", "电池", "电气设备", "汽车服务"),
    "光伏": ("电气设备", "电源设备", "半导体", "元器件", "化工", "专用设备"),
    "算力": ("计算机", "软件服务", "IT设备", "通信设备", "元器件", "半导体"),
}


def _relevance_filter(pro, theme: str, ths_name: str, members: set[str],
                      nmeta: dict[str, tuple[str, str]]) -> set[str] | None:
    """相关性守卫：返回通过筛选的成员代码集合；无守卫规则时返回 None（不筛）。"""
    allowed: tuple[str, ...] | None = None
    for key, inds in THEME_INDUSTRY_GUARD.items():
        if key in theme or key in ths_name:
            allowed = inds
            break
    if not allowed:
        return None
    out = set()
    for c in members:
        _, ind = nmeta.get(c, ("", ""))
        if any(a in ind for a in allowed):
            out.add(c)
    # 若过滤后仍保留了 ≥60% 成员，说明守卫无实质作用 → 放弃过滤
    if len(out) >= len(members) * 0.6:
        return None
    # 若过滤过狠（剩不到 5 只），说明守卫表不适用，放弃过滤
    return out if len(out) >= 5 else None


def _select(cands: list, top_n: int) -> list:
    """取票 = 确定性抽样（与低吸路径同源），不再按 score 取 Top-N。

    依据：组合层实测「按打分取 Top-N」是负增量（Top5 -0.98pp / Top10 -0.98pp /
    Top20 -0.73pp，3 源 x 3 个 N 全为负且越集中越差）。低吸路径已于 2026-09-30
    改为 stable_sample，强势股路径此前漏改。
    """
    from quant.screen.sampling import stable_sample
    if len(cands) <= top_n:
        return sorted(cands, key=lambda c: c.ts_code)
    picked = set(stable_sample([c.ts_code for c in cands], top_n))
    return sorted((c for c in cands if c.ts_code in picked),
                  key=lambda c: c.ts_code)


def screen(theme: str, date: str, top_n: int = 5,
           ths_code: str | None = None) -> dict:
    """在指定题材内筛查潜力龙头。

    ★ 题材上下文（成分股/行情/涨停/ST）统一由 quant.limit_up.theme_ctx 构建并缓存；
      个股日线走 datahub.daily_history 批量取数（原先每只成分股一次 API 调用）。
    ★ 2026-10-13：`ths_code` 非空时直接用该指数（不再子串匹配），保证与
      `classify` / `find_low_absorb` 落在**同一个**指数上。
    """
    pro = _pro()

    ctx = build_ctx(pro, theme, date, ths_code)
    if ctx.error == "no_index":
        return {"theme": theme, "error": "题材未匹配", "candidates": [], "blocked": []}
    if ctx.error == "no_members":
        return {"theme": theme, "error": "题材无成分股", "candidates": [], "blocked": []}

    ths_name = ctx.ths_name
    members = ctx.members
    nmeta = ctx.nmeta
    m = ctx.m
    limit_map = ctx.limit_map

    # ★ 相关性守卫：同花顺概念指数存在收录冗余（实测「固态电池」指数里混入了
    #   滨江集团等地产股），因此对成员做一次「主营相关性」粗筛。
    #   做法：要求候选在当日该题材涨停股的**行业交集**内，或自身行业与题材关键词
    #   有语义重叠。这里用后者（不依赖当日是否有涨停）。
    rel_ok = _relevance_filter(pro, theme, ths_name, members, nmeta)

    # 3) 一次性批量取全部候选的日线（★ 原先在循环里逐票调 daily，200 只成分 = 200 次请求）
    hist_start = (datetime.strptime(date, "%Y%m%d")
                  - timedelta(days=120)).strftime("%Y%m%d")
    hist_map = load_history(pro, [str(c) for c in m["ts_code"]], hist_start, date)

    # 4) 逐个打分
    cands: list[Candidate] = []
    blocked: list[dict] = []
    for _, row in m.iterrows():
        code = str(row["ts_code"])
        name, industry = nmeta.get(code, (code, ""))
        if rel_ok is not None and code not in rel_ok:
            blocked.append({"code": code, "name": name,
                            "why": f"行业({industry})与题材({ths_name})相关性不足，疑为指数收录冗余"})
            continue
        pct = float(row.get("pct_chg") or 0)
        amt_yi = float(row.get("amount") or 0) / 1e5   # 千元 -> 亿
        circ_yi = float(row.get("circ_mv") or 0) / 1e4  # 万元 -> 亿
        tor = float(row.get("turnover_rate") or 0)

        # 近 ~120 个自然日线判均线位置（已由批量取数层按 trade_date 升序返回）
        closes = [float(r["close"]) for r in hist_map.get(code, [])]
        last = closes[-1] if closes else float(row["close"])
        ma20 = ma_at(closes, 20)
        above_ma20 = (ma20 is not None and last > ma20)

        # ---- 硬过滤 ----
        # ★ 2026-11-24（用户定）：价格下限 —— 面值退市 / tick 失真 / 流动性陷阱。
        _px = float(row.get("close") or 0)
        if _px and not price_floor_ok(_px):
            blocked.append({"code": code, "name": name,
                            "why": f"收盘价{_px:.2f}元低于{MIN_PRICE_YUAN:.1f}元（面值/退市风险）"})
            continue
        if amt_yi < 2:
            blocked.append({"code": code, "name": name, "why": f"成交仅{amt_yi:.1f}亿，资金关注不足"})
            continue
        if circ_yi < 30:
            blocked.append({"code": code, "name": name, "why": f"流通盘{circ_yi:.0f}亿偏小，易被控盘"})
            continue

        # ---- 打分 ----
        score, tags = 0.0, []
        # 涨停基因
        if code in limit_map:
            boards = int(limit_map[code].get("limit_times") or 1)
            if boards == 1:
                score += 3.0; tags.append("首板(身位靠前)")
            elif boards == 2:
                score += 2.0; tags.append("二板(已确认)")
            else:
                score += 0.5; tags.append(f"{boards}板(高位)")
        else:
            if pct > 5:
                score += 2.5; tags.append("强势未板(次日有板预期)")
            elif pct > 2:
                score += 1.5; tags.append("温和上涨")
            elif pct > -2:
                score += 0.8; tags.append("横盘待启动")
        # 资金容量
        if amt_yi >= 20:
            score += 2.0; tags.append("成交>20亿")
        elif amt_yi >= 10:
            score += 1.2; tags.append("成交>10亿")
        elif amt_yi >= 5:
            score += 0.6
        # 换手健康
        if 2 <= tor <= 12:
            score += 1.0; tags.append("换手健康")
        elif tor > 25:
            score -= 1.0; tags.append("⚠换手过热")
        # 趋势过滤（不作为买点，只作健康度）
        if above_ma20:
            score += 1.2; tags.append("站上MA20(趋势未破)")
        else:
            tags.append("⚠MA20下方")

        cands.append(Candidate(
            ts_code=code, name=name, theme=ths_name,
            reason="、".join(tags), tags=tags, score=round(score, 2),
            metrics={"pct_chg": round(pct, 2), "amount_yi": round(amt_yi, 2),
                     "circ_mv_yi": round(circ_yi, 1), "turnover": round(tor, 2),
                     "ma20": round(ma20, 2) if ma20 else None,
                     "above_ma20": above_ma20,
                     "boards": int(limit_map[code].get("limit_times") or 0) if code in limit_map else 0},
        ))

    # ★ 排序必须带**唯一 tiebreak**（README 纪律 7）：score 已 round(2)，
    #   并列时若不指定次级键，输出顺序会随上游 `m` 的行序（tushare 返回顺序、
    #   DataFrame 合并/过滤后的次序）漂移 ⇒ 同一输入两次运行可能给出不同候选序列。
    cands = rank_candidates(cands)
    blocked = order_blocked(blocked)
    return {
        "theme": theme,
        "matched_index": {"code": ctx.ths_code, "name": ths_name, "members": len(members)},
        "date": date,
        "candidates": [c.to_dict() for c in _select(cands, top_n)],
        "blocked_count": len(blocked),
        "blocked_sample": blocked[:5],
        "total_scanned": len(m),
        "generated_at": datetime.now().isoformat(timespec="seconds"),
    }


def main() -> int:
    """CLI：按题材筛候选并落 `reports/candidates_<date>.json`（冻结写入）。

    `--themes` 必填；日期不传取最近已完成交易日（`resolve_trade_date` 返回**元组**）。
    """
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=None,
                    help="YYYYMMDD；不传则取最近已完成交易日（见 settings.resolve_trade_date）")
    ap.add_argument("--themes", required=True, help="逗号分隔")
    ap.add_argument("--top", type=int, default=5)
    ap.add_argument("--force-refreeze", action="store_true",
                    help="显式改写已封存的历史日产物（默认拒绝）")
    args = ap.parse_args()

    # ★ 不再硬编码默认日期（纪律 13）：`resolve_trade_date` 返回**元组**，必须解包。
    args.date, _src = resolve_trade_date(args.date)

    themes = [t.strip() for t in args.themes.split(",")]
    out = {}
    for th in themes:
        out[th] = screen(th, args.date, top_n=args.top)
        print(f"\n===== {th} =====", file=sys.stderr)
        for c in out[th]["candidates"]:
            print(f"  {c['score']:5.1f}  {c['name']:8s} {c['reason']}", file=sys.stderr)

    p = REPORT_DIR / f"candidates_{args.date}.json"
    # ★ 内容冻结（2026-10-06，P1-E）：按日命名的候选池属于「已交付派生物」，
    #   跨日重跑不得静默改写（与 theme_pick / playbook 同一套机制）。
    from datahub.freeze import REFUSED_STATUSES, frozen_write_json
    _st, _ = frozen_write_json(p, out, label="candidates",
                               artifact_date=args.date,
                               force=args.force_refreeze)
    if _st in REFUSED_STATUSES:
        print(f"[screen] ⚠ 未更新 {p.name}（{_st}）—— 已保留旧文件",
              file=sys.stderr)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    print(f"\n[screen] → {p}（{_st}）", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
