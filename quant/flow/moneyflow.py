# -*- coding: utf-8 -*-
"""主力资金流（Tushare `moneyflow`，日频）。

为什么不用 Level2
------------------
Tushare 无十档/逐笔；券商 Level2 只在终端（需 QMT 才有 API）。
`moneyflow` 是最接近「主力真实买卖」的**可回测**替代：
  - 大单（lg）：单笔 20~100 万
  - 特大单（elg）：单笔 > 100 万
  - `net_mf_amount` 为当日净流入（万元）

用法
----
>>> net_inflow(code, as_of, days=5)   # 近 5 日累计净流入（万元）
>>> is_outflow(code, as_of, th=5000)  # 5 日净流出 > 5000 万 ⇒ True
"""
from __future__ import annotations

from functools import lru_cache


@lru_cache(maxsize=2048)
def _fetch(code: str, start: str, end: str) -> tuple:
    """返回 ((trade_date, net_mf_amount), ...)，失败返回空元组。"""
    try:
        import sys
        from pathlib import Path
        sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
        import scripts.backtest_plan_portfolio as BP
        pro = BP.TX._pro()
        df = pro.moneyflow(ts_code=code, start_date=start, end_date=end)
        if df is None or not len(df):
            return ()
        out = [(str(r["trade_date"]), float(r["net_mf_amount"] or 0))
               for _, r in df.sort_values("trade_date").iterrows()]
        return tuple(out)
    except Exception:  # noqa: BLE001
        return ()


def net_inflow(code: str, as_of: str, days: int = 5) -> float | None:
    """近 `days` 个交易日累计主力净流入（万元）。无数据返回 None。"""
    import datetime as _dt
    try:
        d0 = _dt.datetime.strptime(as_of, "%Y%m%d")
    except Exception:  # noqa: BLE001
        return None
    # 向前多取 15 个自然日，确保覆盖 days 个交易日
    start = (d0 - _dt.timedelta(days=days * 3 + 10)).strftime("%Y%m%d")
    rows = _fetch(code, start, as_of)
    if not rows:
        return None
    return sum(v for _, v in rows[-days:])


def circ_mv(code: str, as_of: str) -> float | None:
    """流通市值（亿元）。取 `daily_basic` 最近一条。失败返回 None。"""
    try:
        import sys
        from pathlib import Path
        sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
        import scripts.backtest_plan_portfolio as BP
        pro = BP.TX._pro()
        import datetime as _dt
        d0 = _dt.datetime.strptime(as_of, "%Y%m%d")
        start = (d0 - _dt.timedelta(days=10)).strftime("%Y%m%d")
        df = pro.daily_basic(ts_code=code, start_date=start, end_date=as_of,
                             fields="ts_code,trade_date,circ_mv")
        if df is None or not len(df):
            return None
        v = float(df.sort_values("trade_date").iloc[-1]["circ_mv"] or 0)
        return v / 10000.0 if v else None     # 万元 → 亿元
    except Exception:  # noqa: BLE001
        return None


def outflow_ratio(code: str, as_of: str, days: int = 5) -> float | None:
    """近 `days` 日主力净流出 / 流通市值（%）。负数=净流出。"""
    v = net_inflow(code, as_of, days)
    mv = circ_mv(code, as_of)
    if v is None or not mv or mv <= 0:
        return None
    return v / (mv * 10000.0) * 100          # 万元 / 万元 × 100


#: 一票否决阈值：5 日主力净流出 / 流通市值（%）。engine/pick 与日志文案共用此常量。
OUTFLOW_TH_PCT = 0.3


def is_outflow(code: str, as_of: str, th_pct: float = OUTFLOW_TH_PCT, days: int = 5) -> bool:
    """近 `days` 日主力净流出占流通市值超过 `th_pct`（%）⇒ True。

    ★ 2026-11-12 改为**市值相对口径**：一刀切「5000 万」对小盘股过严
      （50 亿市值 5 日成交 5 亿，5000 万已是 10%），对千亿大盘又过松。
      默认 0.3%：5 日累计净流出达流通市值千分之三，属明显出货。
    """
    r = outflow_ratio(code, as_of, days)
    if r is None:
        return False          # 无数据不误杀
    return r < -abs(th_pct)


def flow_veto_candidates(res: dict, as_of: str) -> tuple[set[str], dict]:
    """对「可能进池」的候选做资金流一票否决，返回 `(剔除代码集合, 审计元信息)`。

    ★ 2026-11-14（用户口径）：否决必须发生在 `DAILY_TOP_N` 截断**之前** ——
      旧实现只检查截断后的 1~3 只，首选被否即当日 0 推荐、不会顺延第 2 名。
      现在把「可下单候选」全查一遍，交给 `build_orders(exclude=...)` 前置剔除。

    候选来源：`result.themes[*].picks` 中 `feasible=True` 的票 + `result.buy_recommendations`。
    取数失败（`outflow_ratio` 返回 None）**不误杀**，但计入 `unknown`（旧实现静默放行、无留痕）。
    """
    codes: set[str] = set()
    themes = res.get("themes")
    if isinstance(themes, dict):
        for blk in themes.values():
            for p in (blk.get("picks") or []):
                if p.get("feasible") and p.get("ts_code"):
                    codes.add(str(p["ts_code"]))
    for p in (res.get("buy_recommendations") or []):
        if p.get("ts_code"):
            codes.add(str(p["ts_code"]))

    veto: set[str] = set()
    details: list[dict] = []
    unknown = 0
    for code in sorted(codes):
        ratio = outflow_ratio(code, as_of)
        if ratio is None:
            unknown += 1
        elif ratio < -abs(OUTFLOW_TH_PCT):
            veto.add(code)
            details.append({"ts_code": code, "ratio_pct": round(float(ratio), 2)})
    return veto, {"threshold_pct": OUTFLOW_TH_PCT, "checked": len(codes),
                  "vetoed": details, "unknown": unknown,
                  "source": "tushare moneyflow 5d net_mf_amount / circ_mv"}
