"""P01 价格联动持仓判定。成交归属按信号日和代码锁定，卖单保留至余股清零。"""

from __future__ import annotations

import math

import numpy as np

from config import roles_online as rule, v7
from engine.v7_execution import high_open_cutoff
from .roles_data import regular


def opening_allowed(side, price, reference, upper, lower, *, eligible, halted):
    """开盘约束使用实际原价和当日官方除权参考价。ST 不妨碍已有仓位退出。"""
    if side not in ("buy", "sell"):
        raise ValueError("未知开盘方向")
    if halted or any(
        x is None or not math.isfinite(x) or x <= 0 for x in (price, upper, lower)
    ):
        return False
    if not regular(upper, lower) or not lower - 1e-8 <= price <= upper + 1e-8:
        return False
    if side == "sell":
        return bool(price > lower + 1e-8)
    if not eligible or not reference or not math.isfinite(reference) or reference <= 0:
        return False
    return bool(
        price < upper - 1e-8
        and price < float(high_open_cutoff(reference, rule.ABORT_OPEN_GAP_PCT))
    )


def triggers(closes, protected, peer):
    """买入日收盘即判跟随组。情绪保护仅抑制回撤及到期。"""
    if not len(closes):
        raise ValueError("买入日不能在收盘日之后")
    hits = []
    valid = [float(x) for x in closes if np.isfinite(x)]
    peak = max(valid) if valid else None
    draw = (
        None
        if not valid or not np.isfinite(closes[-1])
        else float(1 - closes[-1] / peak)
    )
    if not protected:
        if draw is not None and closes[-1] <= peak * (1 - rule.TRAIL) + 1e-12:
            hits.append("trail_give")
        if len(closes) >= rule.HOLD_SESSIONS:
            hits.append("max_hold")
    if peer["weak"]:
        hits.append("follow")
    return hits, peak, draw


def judge_one(book, scores, day, position, signal, lock, *, upcoming=()):
    p = book.p
    code = position["code"]
    i, entry, j = p.pos[day], p.pos[position["entry_date"]], p.col[code]
    if entry < 1 or p.days[entry - 1] != signal or entry > i:
        raise ValueError("买入日与信号日非相邻交易日")
    if (
        lock is not None
        and not 1 <= p.pos[signal] - p.pos[lock["confirmed"]] <= rule.MAX_AGE
    ):
        raise ValueError("成交归属的行情不在信号日有效范围")
    lag = scores.get(p.days[i - 1])
    ma7 = float(p.index[i - 7 : i].mean())
    if lag is None or not np.isfinite(ma7) or not np.isfinite(p.index[i]):
        raise ValueError("缺前日情绪或上证指数，不能判断持仓保护")
    protected = bool(lag > v7.SENT_HOLD_MAX and p.index[i] >= ma7)
    peer = book.measure(day, code, lock)
    hits, peak, draw = triggers(p.adj[entry : i + 1, j], protected, peer)
    age = i - entry + 1
    left = max(0, rule.HOLD_SESSIONS - age)
    weak = "、".join(
        label
        for field, label in (("flex", "弹性"), ("followers", "小弟"))
        if peer[field]["weak"]
    )
    why = dict(
        trail_give="最高可比收盘回撤达到 5%",
        max_hold="含买入日已满 4 个交易日",
        follow=f"锁定行情的{weak}组走弱",
    )
    # 未触发且已受保护时，下一日应重新判断，不预报成已发卖单。
    expect = left if left else None
    return dict(
        **{
            k: position.get(k)
            for k in ("code", "name", "entry", "shares", "entry_date")
        },
        signal=signal,
        rule_profile=rule.RULE_PROFILE,
        trade_session=age,
        hold_days=age - 1,
        max_hold_days=rule.HOLD_SESSIONS - 1,
        hold_days_left=left,
        rule=hits[0] if hits else None,
        exit_rules=hits,
        reasons=[why[k] for k in hits],
        action="sell" if hits else "hold",
        exit_signal_date=day if hits else None,
        pending_exit=bool(hits),
        protected=protected,
        lag_score=lag,
        ma7_index=ma7,
        sell_signal_expected_date=(
            day
            if hits
            else upcoming[left - 1]
            if left and len(upcoming) >= left
            else None
        ),
        sell_date_expected=(
            upcoming[0]
            if hits and upcoming
            else upcoming[expect]
            if not hits and expect and len(upcoming) > expect
            else None
        ),
        close=float(p.close[i, j]) if np.isfinite(p.close[i, j]) else None,
        peak_adjusted=peak,
        drawdown=draw,
        peer=peer,
        wave=lock["wave"] if lock else None,
        confirmed=lock["confirmed"] if lock else None,
    )


def plan(rec, exits, recon, kill):
    """单仓，收盘仍有仓位时不预支开盘卖款。未知风险和不完整输入均禁止新增。"""
    rows = (exits or {}).get("positions") or []
    sell = [r["code"] for r in rows if r["action"] == "sell"]
    held = [r["code"] for r in rows if r["action"] != "sell"]
    mode = "buy"
    status = (recon or {}).get("status")
    level = (kill or {}).get("level")
    if (kill or {}).get("block_new") or level == "L1":
        mode = "kill_switch"
    elif (
        status not in ("consistent", "empty")
        or level not in ("ok", "L0", "L2")
        or len(rows) > 1
        or any(r.get("action") not in ("hold", "sell", "nodata") for r in rows)
        or (exits or {}).get("status") != ("ok" if rows else "empty")
        or sorted(sell + held) != sorted(r["code"] for r in recon.get("derived", []))
        or rec.get("tail30_missing")
        or rec.get("input_error")
    ):
        mode = "unverified"
    elif rows:
        mode = "full"
    picks = rec.get("candidates") or []
    if mode == "buy":
        if not rec.get("market_pass") or not picks:
            mode = "flat"
        elif (
            not picks[0].get("code")
            or "peer_lock" not in picks[0]
            or picks[0].get("peer", {}).get("weak") is not False
        ):
            mode = "unverified"
    buy = picks[0]["code"] if mode == "buy" else None
    return dict(
        mode=mode,
        sell_codes=sell,
        hold_codes=held,
        buy_code=buy,
        kill_level=level,
        abort_open_gap=rule.ABORT_OPEN_GAP_PCT,
        no_rotation=True,
    )
