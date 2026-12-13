# -*- coding: utf-8 -*-
"""P01 飞书通用口径。层表来自 v7_layers，部署验收核对回放与原始凭证。"""
from __future__ import annotations

from config import roles_online as R


def _bench_by_year(root, end, start=None):
    """上证价格指数年度涨跌（%），最后一年截至 end。"""
    import pickle
    p = root / "data" / "index" / "sse_daily.pkl"
    try:
        sse = pickle.loads(p.read_bytes())
    except Exception:
        return {}
    days = sorted(d for d, row in sse.items() if isinstance(row, dict) and row.get("close")
                  and (not start or d >= start) and d <= end)
    if not days or days[-1] != end or (start and days[0] != start):
        return {}
    # 与收益表一致，第一段以回放首日收盘为基准，后续年度承接前一交易日收盘。
    anchor = float(sse[days[0]]["close"])
    out = {}
    for i, day in enumerate(days):
        if i + 1 < len(days) and days[i + 1][:4] == day[:4]:
            continue
        close = float(sse[day]["close"])
        if anchor > 0:
            out[day[:4]] = (close / anchor - 1) * 100
        anchor = close
    return out


def rows() -> list[list[str]]:
    return [
        ["项目", "口径", "备注"],
        ["版本/口径", R.RULE_PROFILE, "2026-12-14 收盘起 · " + R.params_snapshot()["sha256"]],
        ["切换", "首个早晨只发切换提示，旧买单取消。", "以真实成交流水核对持仓，旧仓保留原卖点。"],
        ["工作日 09:00", "仅核对上一交易日正式归档。", "仅转发一次，不补算、不读旧工作文件。"],
        ["工作日 20:00", "完整收盘数据到齐后建库、选股、对账和存档。", "今日确认的行情最早下一交易日收盘可用。"],
        ["研究对照", R.REFERENCE, "2022-01-04 至 2026-12-04，真实价格回放，按比例计费。"],
        ["历史回放", "96 笔，54 胜，扣费胜率 56.25%，累计 +1,255.99%，最大回撤 21.62%。",
         "2026 年参与选参，历史行业有回补。仅作研究，不能代替上线业绩。"],
        ["执行范围", "仅计划提醒与登记核对。", "不连接券商下单。买卖以实际成交为准。"],
        ["追溯", "docs/P01_ROLES_HARNESS.md", "查看 daily_<日期>.json、对应正式快照与锁定群成员。"],
    ]
