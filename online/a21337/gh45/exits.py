"""仅用截至收盘的复权价格判定退出。每一份自首次触发进入不可撤销队列。"""

from __future__ import annotations

from math import floor, isfinite

from config import a21337_gh45 as cfg
from ..provider import check


def pieces(style):
    weights = (
        [(0, cfg.FIRST_PART), (1, 100 - cfg.FIRST_PART)]
        if style == "split"
        else [(1, 100)]
    )
    return [
        dict(part=i, pct=pct, trigger="", due="", reason="", lift_bp=0, waited=0)
        for i, pct in weights
    ]


def strength(pos):
    """最多三步。持有不足四天时由实付复权成本起算，峰值不取日内最高。"""
    price, cost, peak = pos["mark"], pos["cost"], pos["peak"]
    recent = pos["recent"]
    check(
        len(recent) == min(4, pos["days"])
        and recent
        and recent[-1] == price
        and peak >= max(cost, *recent) > 0
        and cost > 0
        and min(recent) > 0,
        "持仓峰值、成本或短历史缺失",
    )
    points = recent if len(recent) == 4 else [cost, *recent]
    unit = max(0.01, pos["a0"])

    def clip(v):
        return max(-1.0, min(1.0, v))

    pnl = clip((price / cost - 1) / unit)
    fade = clip(1 + 2 * (price / peak - 1) / unit)
    move = distance = direction = 0.0
    for a, b in zip(points, points[1:]):
        if abs(b - a) > cfg.EPS * a:
            move += b - a
            distance += abs(b - a)
            direction += 1 if b > a else -1
    h12 = 25 * (
        move / max(distance, 1e-12) + direction / (len(points) - 1) + pnl + fade
    )
    return 100 * pnl, h12


def renew(pos, h2, h12, m7):
    """达到基准持有期才调用。G 一次审批，H 每晚重验一晚。"""
    terms = pos["terms"]
    elapsed = pos["days"] - terms["span"]
    check(elapsed >= 0, "未达续持时点")
    if not terms["extra"]:
        return "基准到期"
    if elapsed >= terms["extra"]:
        return "续持达上限"
    if terms["style"] == "G":
        h, m, step = cfg.G_THRESHOLD
        if elapsed == 0:
            room = min(h2 - h, m7 - m)
            pos["approved_extra"] = (
                min(terms["extra"], 1 + floor((room + cfg.POINT_EPS) / step))
                if room >= -cfg.POINT_EPS
                else 0
            )
        if elapsed >= pos["approved_extra"]:
            if elapsed:
                return "批准续期已用完"
            return "市况转弱，停止续持" if m7 < m - cfg.POINT_EPS else "领涨续持未通过"
        if m7 < m - cfg.POINT_EPS:
            return "市况转弱，停止续持"
    else:
        h, m = cfg.H_THRESHOLD
        if m7 < m - cfg.POINT_EPS:
            return "市况转弱，停止续持"
        if h12 < h - cfg.POINT_EPS:
            return "突破续持未通过"
    return ""


def evaluate(pos, day, next_day, regime, has_signal):
    """更新仍未触发的余份。触发次日才可申报，停牌或未确认同样消耗提价时钟。"""
    t = pos["terms"]
    age = pos["days"]
    price, peak = pos["mark"], pos["peak"]
    h2, h12 = strength(pos)
    calm, m7 = regime["calm"], regime["m7"]
    check(isfinite(m7) and pos["entry_day"] <= day < next_day, "续持时点或市场指标无效")
    state = dict(h2=h2, h12=h12, m7=m7, renew=False, signal=has_signal)
    pos["review"] = state
    if all(x["trigger"] for x in pos["pieces"]):
        return
    reason = ""
    can_lift = calm
    due = age >= t["span"]
    if pos["side"] == cfg.BREAKOUT and price <= peak * (1 - cfg.TRAIL * 0.01 + cfg.EPS):
        reason = "突破回落 2%"
        can_lift = calm and due
    elif due:
        reason = renew(pos, h2, h12, m7)
    # 先判回落和到期。已有的卖因不能改为利润保护，也不能被后来的市况撤销。
    if (
        not reason
        and pos["wallet"] == cfg.FAST
        and pos["a0"] > 0
        and m7 < -cfg.POINT_EPS
        and peak >= pos["cost"] * (1 + cfg.PROTECT * pos["a0"] - cfg.EPS)
    ):
        reason = "快侧利润保护"
        can_lift = False
    for piece in pos["pieces"]:
        if piece["trigger"]:
            continue
        why = reason
        if not why and t["style"] == "split":
            if (
                piece["part"] == 0
                and age >= cfg.FIRST_AGE
                and price < peak * (1 - cfg.EPS)
                and has_signal
            ):
                why = "回落且当晚有首名"
            if (
                piece["part"] == 1
                and age >= cfg.SECOND_AGE
                and price <= pos["recent"][-1 - cfg.CHECK_BACK] * (1 + cfg.EPS)
            ):
                why = "三日转弱"
        if why:
            piece.update(
                trigger=day,
                due=next_day,
                reason=why,
                lift_bp=t["lift"] if can_lift else 0,
            )
    state["renew"] = bool(due and not reason and t["extra"])


def quote(piece, reference, lower, upper):
    check(
        0 < lower < reference < upper < 9999900
        and piece["trigger"]
        and piece["waited"] >= 0,
        "卖价或待卖时钟异常",
    )
    if piece["lift_bp"] and piece["waited"] < cfg.LIFT_DAYS:
        return max(
            lower,
            min(upper - 1, (reference * (10_000 + piece["lift_bp"]) + 9999) // 10_000),
        )
    return lower
