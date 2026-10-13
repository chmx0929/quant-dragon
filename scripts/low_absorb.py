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
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from config.settings import DATA_DIR, resolve_trade_date  # noqa: E402
from datahub.daily_history import load_history  # noqa: E402
from datahub.freeze import REFUSED_STATUSES, frozen_write_json  # noqa: E402
from quant.limit_up.theme_ctx import build as build_ctx  # noqa: E402
from quant.screen.sampling import stable_sample  # noqa: E402

LEVEL_DIR = DATA_DIR / "levels"
LEVEL_DIR.mkdir(parents=True, exist_ok=True)


def _pro():
    from datahub.rate_limit import get_pro
    return get_pro()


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
    for _, row in m.iterrows():
        code = str(row["ts_code"])
        pct = float(row.get("pct_chg") or 0)
        amt_yi = float(row.get("amount") or 0) / 1e5
        circ_yi = float(row.get("circ_mv") or 0) / 1e4
        tor = float(row.get("turnover_rate") or 0)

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
        if amt_yi < 2:
            blocked.append({"code": code, "why": f"成交{amt_yi:.1f}亿过低"})
            continue

        # 放量与均线（批量取数层，已按 trade_date 升序）
        rows_h = hist_map.get(code, [])
        amts = [float(r["amount"]) for r in rows_h]
        closes = [float(r["close"]) for r in rows_h]
        if len(closes) < 21:
            continue
        amt5_prev = sum(amts[-6:-1]) / 5 if len(amts) >= 6 else 0
        vol_ratio = amt_yi / (amt5_prev / 1e5) if amt5_prev else 0
        # 条件 3
        if vol_ratio < 1.2:
            blocked.append({"code": code, "why": f"未放量({vol_ratio:.2f}x)"})
            continue
        # 条件 4
        if not (2 <= tor <= 15):
            blocked.append({"code": code, "why": f"换手{tor:.1f}%不健康"})
            continue
        ma20 = sum(closes[-20:]) / 20
        last = closes[-1]
        dist_ma20 = (last / ma20 - 1) * 100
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

        out.append({
            "ts_code": code, "name": ctx.name_of(code), "theme": ths_name,
            "score": round(score, 2), "reason": "、".join(tags), "tags": tags,
            "metrics": {"pct_chg": round(pct, 2), "amount_yi": round(amt_yi, 2),
                        "circ_mv_yi": round(circ_yi, 1), "turnover": round(tor, 2),
                        "vol_ratio": round(vol_ratio, 2),
                        "ma20": round(ma20, 2), "dist_ma20_pct": round(dist_ma20, 2),
                        "close": round(last, 2)},
        })
    # ★ 取票改为确定性抽样（与已验证的 B2 组同口径），不再按 score 排序取 Top。
    #   见模块 docstring「关于取哪几只」。score 仍保留在结果里，但只是解释标签。
    qualified = sorted(c["ts_code"] for c in out)
    picked = set(stable_sample(qualified, top_n))
    out = sorted((c for c in out if c["ts_code"] in picked),
                 key=lambda c: c["ts_code"])
    return {
        "theme": theme, "matched_index": {"code": ctx.ths_code, "name": ths_name},
        "date": date, "candidates": out,
        "total_qualified": len(qualified),
        "selection": "stable_sample",       # 取票方式，便于审计与 diff
        "score_used_for_selection": False,  # 显式声明：score 不参与选择
        "blocked_count": len(blocked), "blocked_sample": blocked[:5],
        "total_scanned": len(m),
    }


def main() -> int:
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
