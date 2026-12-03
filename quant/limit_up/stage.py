#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""板块行情阶段鉴别器 —— 判断一个题材当前处在哪一段。

浩哥的问题：「如果无法提前买入潜力龙头等待行情，那板块行情初期适合买入的
股票进行推荐」——这个问题的前提是**必须先能判断"现在是不是初期"**。
本模块就干这件事。

六个阶段的判据（全部用日线数据可算，不依赖任何未来信息）
--------------------------------------------------------
1. **启动期(ignition)**   ：板块指数首次放量突破 MA20，涨停家数从 0→1~2
     特征：横盘很久后第一次异动。最优买点在"首次放量+首板出现"的次日。
2. **发酵期(early)**      ：涨停家数 2~5，出现 2 板，梯队开始成形
     ★ 这是"初期"的核心区间 —— 有确认但未加速，是**最适合买入**的阶段。
3. **加速期(acceleration)**：涨停家数 ≥6 或最高板 ≥4，赚钱效应外溢
     风险：此时买入 = 接力高位，盈亏比恶化。
4. **高潮期(climax)**     ：涨停家数 ≥10 或最高板 ≥6，情绪顶点
     对策：**只卖不买**。
5. **分歧期(divergence)** ：涨停仍在但炸板率上升、中军走弱
     对策：减仓。
6. **退潮期(recession)** ：涨停家数腰斩、最高板断板
     对策：空仓等待。

设计原则
--------
- **只用量价事实**：涨停家数、最高板、板块指数涨跌幅与成交量、均线位置。
- **可回溯**：给定任意历史交易日都能算出当时的阶段判定（无未来函数）。
- **给分不给"确定结论"**：输出 stage + confidence + 依据明细，让使用者自己判断。
"""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from config.settings import DATA_DIR  # noqa: E402
from datahub.freeze import REFUSED_STATUSES, frozen_write_json  # noqa: E402

#: **降级计数器**（P2-H，2026-10-06）：口径降级必须留痕、可被事后归因。
#  ★ 原先三处 `except Exception: pass` 会把「口径悄悄变了」这件事完全吞掉：
#    ST 名单缺失 ⇒ 样本混入 ST；指数取数失败 ⇒ 滑到合成代理指数；
#    政策标签解析失败 ⇒ category 静默降级。这些都属纪律 12 那一类。
_FALLBACKS: dict[str, int] = {}

#: **题材指数解析失败原因**（2026-10-13）：把「题材作废」从静默变为可解释。
#  key=题材名，value=失败原因（A 股无此概念 / 指数停更 / 无候选）。
_RESOLVE_FAILS: dict[str, str] = {}

STAGE_DIR = DATA_DIR / "stages"
STAGE_DIR.mkdir(parents=True, exist_ok=True)


# 阶段定义：名称 -> (中文名, 是否可买, 仓位建议系数)
STAGE_META: dict[str, tuple[str, bool, float]] = {
    "ignition":     ("启动期", True, 0.5),
    "early":        ("发酵期", True, 1.0),
    "acceleration": ("加速期", False, 0.3),
    "climax":       ("高潮期", False, 0.0),
    "divergence":   ("分歧期", False, 0.3),
    "recession":    ("退潮期", False, 0.0),
}


@dataclass
class StageResult:
    """题材阶段判定结果（启动 / 发酵 / 高潮 / 分歧 / 退潮 / unknown）。

    ★ `buy_allowed` 是**提示性**结论：题材不在启动/发酵期时不建议买入，
      但它不是硬闸门 —— 真正的可下单判据在 `engine.pick` 的风险预算里。
    ★ 2026-11-17（用户定）：阶段闸门**默认关闭**（`config.strategy.STAGE_GATE_ENABLED=False`），
      此字段只用于展示与事后归因，不再阻止题材出候选。关闭依据：
      `scripts/backtest_stage_gate.py`（有闸门 −9.68% vs 无闸门 −9.13%）。
    """

    theme: str
    date: str
    stage: str = "unknown"
    stage_cn: str = ""
    buy_allowed: bool = False
    position_hint: float = 0.0
    confidence: float = 0.0
    evidence: list[str] = field(default_factory=list)
    metrics: dict = field(default_factory=dict)
    history: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        """转 dict；`history` **只留最近 10 条**（全量序列会让产物随运行次数膨胀）。"""
        d = self.__dict__.copy()
        d["history"] = self.history[-10:]
        return d


def _pro():
    """取带限流的 pro（延迟导入）。"""
    from datahub.rate_limit import get_pro
    return get_pro()


def _theme_daily_series(pro, theme: str, start: str, end: str,
                        ths_code: str | None = None) -> list[dict]:
    """取题材板块指数的日线（用于判放量/均线/位置）。

    优先用同花顺概念指数；失败则用该题材成分股等权合成的代理指数。

    ★ 2026-10-13：`find_ths_index` 现传 `end`（目标日）⇒ 启用**新鲜度闸门**。
      原先不过滤交易所，导致：
        · 「电气设备」命中 **港** 股指数 871011.TI（已停更于 2026-07-24）⇒ 静默作废
        · 「电子商务」命中 **港** 股指数 875122.TI（**A 股无任何同名指数**）
      ⇒ **用海外指数判断 A 股板块阶段**。现改为只取 A 股指数，停更则 fail-closed。

    ★ 2026-10-13（同日第二次加固）：新增 `ths_code` —— 调用方（`theme_pick`）已把
      题材名钉到确定的指数时，**直接用它，不再做子串匹配**。这消除了「同一题材名
      在 classify / low_absorb / screen 三处各自匹配、可能落到不同指数」的隐患。
    """
    from quant.limit_up.ths_index import find_ths_index, members_of

    if ths_code:
        idx = [(str(ths_code), str(theme), 0)]
    else:
        idx = find_ths_index(pro, theme, end)
    if not idx:
        # 区分「A 股无此概念」/「指数停更」/「无候选」，不再静默作废（纪律 21 同族）
        try:
            from quant.ths_concept.resolve import resolve_theme
            _r = resolve_theme(pro, theme, end)
            _RESOLVE_FAILS[theme] = _r.reason
        except Exception as e:  # noqa: BLE001
            _RESOLVE_FAILS[theme] = f"解析异常 {type(e).__name__}: {e}"
        return []                     # 题材未匹配，无数据可判
    ths_code = idx[0][0]
    try:
        df = pro.ths_daily(ts_code=ths_code, start_date=start, end_date=end)
        if len(df):
            df = df.sort_values("trade_date")
            # ★ 字段口径实测：ths_daily 提供 vol（成交量），无 amount 字段；
            #   涨跌幅字段名为 pct_change（不是 pct_chg）。此处统一为内部口径。
            return [{"trade_date": str(r["trade_date"]),
                     "close": float(r["close"]),
                     "pct_chg": float(r.get("pct_change") or 0),
                     "vol": float(r.get("vol") or 0),
                     "amount": float(r.get("vol") or 0)}
                    for _, r in df.iterrows()]
    except Exception as e:  # noqa: BLE001
        # ★ P2-H（2026-10-06）：原先静默 `pass` ⇒ 静默滑到「成分股等权合成」这条
        #   **口径降级**路径（合成代理指数的波动幅度与真实板块指数不同），
        #   而调用方完全看不出来。改为**可见降级**：打 stderr + 计数。
        _FALLBACKS["index_synth"] = _FALLBACKS.get("index_synth", 0) + 1
        print(f"[stage] ⚠ ths_daily 取数失败（{type(e).__name__}: {e}）—— "
              f"改用成分股等权合成代理指数（口径降级）", file=sys.stderr)

    # 退化：用成分股等权合成
    # ★ 2026-10-01 修正（P1-3）：原先写 `sorted(members_of(...))[:60]` ——
    #   `sorted` 是按 ts_code 字典序，而 ts_code 前缀 ≈ 交易所（000xxx 深主板
    #   排在 600xxx 沪主板之前）⇒ 前 60 只**全是深市**，沪市成分被系统性剔除，
    #   合成的代理指数只代表半个题材。改用全项目统一实现 `stable_sample`
    #   （sha1 稳定排序，可复现且无前缀偏差，见 quant/screen/sampling.py）。
    from quant.screen.sampling import stable_sample
    members = stable_sample(members_of(pro, ths_code), 60)
    if not members:
        return []
    try:
        df = pro.daily(ts_code=",".join(members), start_date=start, end_date=end)
    except Exception:  # noqa: BLE001
        return []
    if not len(df):
        return []
    g = df.groupby("trade_date").agg(
        close=("close", "mean"), pct_chg=("pct_chg", "mean"),
        amount=("amount", "sum")).reset_index().sort_values("trade_date")
    return [{"trade_date": str(r["trade_date"]), "close": float(r["close"]),
             "pct_chg": float(r["pct_chg"]), "vol": 0.0,
             "amount": float(r["amount"])} for _, r in g.iterrows()]


def _theme_limit_stats(pro, theme: str, date: str) -> dict:
    """该题材当日的涨停家数 / 最高板 / 首板数 / 真实炸板率。

    ★ 炸板口径修正：不能用 open_times>0（那只是"盘中开过板但最终封住"），
      必须用 limit_list_d(limit_type="Z") 的真实炸板名单。
    """
    from quant.limit_up.ths_index import find_ths_index, members_of

    zero = {"count": 0, "max_boards": 0, "first_boards": 0, "broken": 0,
            "broken_ratio": 0.0}
    # ★ 2026-10-13：传 date ⇒ 启用 A 股过滤 + 新鲜度闸门（原先不过滤交易所）
    idx = find_ths_index(pro, theme, date)
    if not idx:
        return zero
    members = set(members_of(pro, idx[0][0]))
    try:
        lim = pro.limit_list_d(trade_date=date, limit_type="U")
    except Exception:  # noqa: BLE001
        return zero
    if not len(lim):
        return zero
    sub = lim[lim["ts_code"].isin(members)]
    # 真实炸板名单（Z）
    try:
        zb = pro.limit_list_d(trade_date=date, limit_type="Z")
        broken = set(zb["ts_code"]) & members if len(zb) else set()
    except Exception:  # noqa: BLE001
        broken = set()
    if not len(sub):
        # 当日该题材无涨停但名单里有炸板 → 炸板率记 100%（全部尝试封板的都失败）
        return {**zero, "broken": len(broken),
                "broken_ratio": 1.0 if broken else 0.0}
    boards = sub["limit_times"].fillna(1).astype(int)
    n_up, n_broken = len(sub), len(broken)
    denom = n_up + n_broken
    return {
        "count": int(n_up),
        "max_boards": int(boards.max()),
        "first_boards": int((boards == 1).sum()),
        "broken": int(n_broken),
        "broken_ratio": round(n_broken / denom, 3) if denom else 0.0,
    }


def classify(theme: str, date: str, lookback_days: int = 30,
             ths_code: str | None = None) -> StageResult:
    """判定题材在 date 当日所处的行情阶段。

    `ths_code` 非空时**直接使用该指数**，跳过子串匹配（由 `theme_pick` 统一解析后传入）。
    """
    pro = _pro()
    res = StageResult(theme=theme, date=date)

    # 取足够长的窗口算均线与放量（timedelta 由模块顶部导入）
    dd = datetime.strptime(date, "%Y%m%d")
    start = (dd - timedelta(days=lookback_days * 3)).strftime("%Y%m%d")

    series = _theme_daily_series(pro, theme, start, date, ths_code=ths_code)
    if not series:
        why = _RESOLVE_FAILS.get(theme)
        res.evidence.append(
            f"题材指数数据缺失，无法判定（{why}）" if why else "题材指数数据缺失，无法判定")
        res.metrics["resolve_fail"] = why or "unknown"
        return res

    closes = [s["close"] for s in series]
    amts = [s["amount"] for s in series]
    if len(closes) < 21:
        res.evidence.append(f"板块指数只有 {len(closes)} 根K线，样本不足")
        return res

    ma20 = sum(closes[-20:]) / 20
    last_close = closes[-1]
    above = last_close > ma20
    # 近5日均量 vs 前20日均量（放量倍数）
    amt5 = sum(amts[-5:]) / 5 if len(amts) >= 5 else 0
    amt20_prev = sum(amts[-25:-5]) / 20 if len(amts) >= 25 else (sum(amts[:-5]) / max(len(amts) - 5, 1))
    vol_ratio = round(amt5 / amt20_prev, 2) if amt20_prev else 0.0

    # 该题材涨停统计（当日 + 近5日趋势）
    stat_today = _theme_limit_stats(pro, theme, date)
    # 近5日涨停家数序列
    cal_days: list[str] = []
    try:
        cal = pro.trade_cal(exchange="SSE", start_date=start, end_date=date)
        cal_days = sorted(d for d in cal[cal["is_open"] == 1]["cal_date"].astype(str))
    except Exception:  # noqa: BLE001
        cal_days = []
    recent = cal_days[-6:-1] if len(cal_days) >= 6 else cal_days[:-1]
    hist_counts = []
    for d in recent:
        s = _theme_limit_stats(pro, theme, d)
        hist_counts.append({"date": d, **s})
    res.history = hist_counts + [{"date": date, **stat_today}]

    cnt = stat_today["count"]
    mb = stat_today["max_boards"]
    fb = stat_today["first_boards"]
    broken_ratio = stat_today["broken_ratio"]
    prev_cnt = hist_counts[-1]["count"] if hist_counts else 0
    prev_mb = hist_counts[-1]["max_boards"] if hist_counts else 0

    res.metrics = {
        "close": round(last_close, 2), "ma20": round(ma20, 2), "above_ma20": above,
        "vol_ratio_5v20": vol_ratio, "limit_count": cnt, "max_boards": mb,
        "first_boards": fb, "broken": stat_today["broken"],
        "broken_ratio": broken_ratio,
        "prev_limit_count": prev_cnt, "prev_max_boards": prev_mb,
        "bars": len(closes),
    }
    ev = res.evidence

    # ---------- 阶段判定 ----------
    # ★ 关键修正（2026-09-30 用房地产历史形态校准）：
    #   不能只看"绝对值"（涨停几家），必须看"环比变化"。
    #   实测形态：9/16启动(1) → 9/18发酵(3,3板) → 9/21加速(7,4板)
    #            → 9/23分歧(4炸板) → 9/24退潮(0) → 9/28-29二次启动(1→6)
    #   9/29 虽"6涨停"看似加速，但前日才 1 家、环比 +500%，
    #   且高位板断层（最高仅2板）——这是典型的「重启期」，应按发酵期处理。
    growth = (cnt - prev_cnt) / prev_cnt if prev_cnt > 0 else (999 if cnt > 0 else 0)

    if cnt == 0 and prev_cnt == 0:
        stage = "recession"
        ev.append(f"题材连续无涨停（今日0 / 前日{prev_cnt}），处于退潮或未启动")
    elif cnt == 0 and prev_cnt > 0:
        stage = "recession"
        ev.append(f"涨停家数归零（前日{prev_cnt}家→今日0），退潮确认")
    elif mb >= 6 or cnt >= 10:
        stage = "climax"
        ev.append(f"最高板{mb}板 / 涨停{cnt}家，已达情绪高潮区")
    elif broken_ratio >= 0.4 and cnt >= 3:
        stage = "divergence"
        ev.append(f"真实炸板率{broken_ratio:.0%}"
                  f"（封住{cnt}家 / 炸板{stat_today['broken']}家），分歧加剧")
    # ★ 重启/初期优先判定：环比暴增且高度未起
    elif cnt >= 2 and mb <= 3 and (growth >= 1.0 or prev_cnt <= 1):
        stage = "early"
        ev.append(f"涨停家数 {prev_cnt}→{cnt}（环比 {growth:.0%}）但高度仅{mb}板，"
                  f"属「重启/初期」——有扩散无高度，最宜布局")
    elif mb >= 4 or cnt >= 6:
        stage = "acceleration"
        ev.append(f"最高板{mb}板 / 涨停{cnt}家，进入加速期")
    elif mb == 3 or (cnt >= 3 and mb >= 2):
        stage = "early"
        ev.append(f"高度{mb}板 + 涨停{cnt}家 + 首板{fb}只，梯队成形，属发酵期")
    elif cnt >= 2 and prev_cnt <= 1:
        stage = "ignition"
        ev.append(f"涨停家数 {prev_cnt}→{cnt}，首次扩散，配合放量{vol_ratio}x")
    elif cnt >= 1 and mb <= 2:
        stage = "ignition"
        ev.append(f"仅有{mb}板{cnt}家涨停，处启动初期")
    else:
        stage = "early"
        ev.append(f"涨停{cnt}家、最高{mb}板，判为发酵期（兜底）")

    # 附加修正：放量不足时降级信心
    conf = 0.7
    if not above:
        conf -= 0.15
        ev.append("⚠ 板块指数位于 MA20 下方，趋势未确认")
    if vol_ratio < 1.1:
        conf -= 0.15
        ev.append(f"⚠ 近5日量能仅为前20日的{vol_ratio}x，未见明显放量")
    if vol_ratio >= 1.5:
        conf += 0.15
        ev.append(f"近5日放量至前20日的{vol_ratio}x，量能配合良好")
    if cnt > prev_cnt:
        ev.append(f"涨停家数环比增加（{prev_cnt}→{cnt}）")
    elif cnt < prev_cnt:
        ev.append(f"⚠ 涨停家数环比减少（{prev_cnt}→{cnt}）")

    res.stage = stage
    res.stage_cn, res.buy_allowed, res.position_hint = STAGE_META[stage]
    res.confidence = round(max(0.1, min(0.95, conf)), 2)
    return res


def main() -> int:
    """CLI：给指定题材判阶段（`--themes` 必填），stdout 打 JSON。

    ★ 指数**停更**会 fail-closed 剔除，此时输出里如实写明原因，而不是给个 unknown 了事。
    """
    sys.stdout.reconfigure(encoding="utf-8")
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=None,
                    help="YYYYMMDD；不传则取最近已完成交易日")
    ap.add_argument("--themes", required=True)
    args = ap.parse_args()

    # ★ 不再硬编码默认日期（纪律 13）；resolve_trade_date 返回元组，必须解包。
    from config.settings import resolve_trade_date
    args.date, _src = resolve_trade_date(args.date)
    out = {}
    for th in [t.strip() for t in args.themes.split(",")]:
        out[th] = classify(th, args.date).to_dict()
        r = out[th]
        print(f"\n===== {th} ===== {r['stage_cn']} (置信度 {r['confidence']})",
              file=sys.stderr)
        for e in r["evidence"]:
            print(f"   · {e}", file=sys.stderr)
    p = STAGE_DIR / f"stage_{args.date}.json"
    # ★ P1-2（2026-10-04）：接入内容冻结 —— 不传则改了代码重跑会**悄悄改写**
    #   已过去交易日的阶段结论（与 P0-2「重跑产出不同结果」同源）。
    _st, _det = frozen_write_json(p, out, label="stage", artifact_date=args.date)
    if _st in REFUSED_STATUSES:
        print(f"[stage] ⚠ 未写入（{_st}）—— 该日阶段已封存且内容不同；"
              f"旧内容已保留。确要覆盖请加 QUANT_FREEZE=0 重跑。", file=sys.stderr)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
