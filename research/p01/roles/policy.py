"""候选门和买卖条件。编号只用于实验。只读取明确标在该日或更早收盘的观测。"""

from __future__ import annotations

import numpy as np
from numba import njit

from .group import F
from .capture import LENGTH

POOLS = (
    "原排序",
    "核心优先",
    "仅核心",
    "龙头或中军优先",
    "仅龙头或中军",
    "龙头兼中军优先",
    "仅多角色",
    "非核心优先",
    "排除核心",
    "同组当日最强优先",
    "同组当日偏弱优先",
    "龙头仍封板优先",
    "群组走强优先",
    "同组弹性或小弟最强优先",
)
BUYS = (
    "原突破",
    "龙头封板",
    "龙头封板或弹性小弟强",
    "避断板或炸板",
    "避弹性或小弟弱",
    "避群组普跌",
    "信号涨幅≤9.5%",
    "≤9.5%且避断炸弱",
    "开盘低于+3%",
    "开盘低于参考昨收",
    "有强度上限+9.5%否则+3%",
    "突破放宽至3%",
    "突破放宽至4.5%",
    "3%至6%需封板或扩散",
    "4.5%至6%需封板或扩散",
    "延迟1日",
    "延迟1日避断炸弱",
    "延迟1日等同组增强",
    "延迟1日等回踩",
    "延迟1日回踩且避断炸弱",
    "延迟2日",
    "延迟2日等增强",
    "避龙头封板且跟随强",
    "龙头封板跟随未强",
    "无角色走弱且同组过半上涨",
    "≤9.5%且开盘低于+3%",
    "≤9.5%且弱时缩窄开盘上界",
    "避角色恐慌",
    "拒绝三日内两次跌停或低于3元",
    "延迟1日原股票收阳",
    "延迟1日个股收阳且同伴增强",
)
DELAY = np.zeros(len(BUYS), np.int32)
DELAY[[15, 16, 17, 18, 19, 29, 30]] = 1
DELAY[[20, 21]] = 2
WIDEN = (11, 12, 13, 14)
SELLS = (
    "原卖点",
    "龙头均未封",
    "龙头昨封今断",
    "龙头触板未封",
    "龙头走弱",
    "中军走弱",
    "弹性走弱",
    "小弟走弱",
    "弹性或小弟走弱",
    "弹性和小弟均弱",
    "弹性或小弟转弱",
    "弹性或小弟连续弱",
    "同组普跌",
    "龙头断炸或跟随弱",
    "本股未封",
    "本股炸板",
    "强势暂缓普通卖点一次",
    "强势续抱至转弱或第6日",
    "用同伴弱替代行业卖点",
    "跟随转弱或回撤5%或第4日",
    "持1日",
    "持2日",
    "持3日",
    "另加盈8亏5",
    "有浮盈且跟随弱",
    "弹性小弟恐慌",
    "龙头均值跌",
    "弹性多数跌",
    "小弟多数跌",
    "龙头未封且跟随弱",
    "浮盈且封板续抱至断或第8日",
    "仅去行业卖点",
    "强势时忽略个股放量跌",
    "有浮亏且跟随弱",
    "群组转跌",
    "自身冲高回落且同伴弱",
    "龙头断板或炸板",
    "龙头断炸或跟随刚转弱",
    "同伴恐慌或龙头断板",
    "回撤5%或第4日",
    "龙头续封且有扩散才暂缓",
    "群组强势续抱",
    "跟随强势续抱",
    "同组恐慌",
    "任一弹性或小弟多数跌",
    "仅龙头封板暂缓",
    "实体收阴与同伴弱",
    "龙头转弱替代行业",
)
DIRECT = {
    1: "no_seal",
    2: "lost_seal",
    3: "failed_touch",
    4: "leader_weak",
    5: "anchor_weak",
    6: "flex_weak",
    7: "followers_weak",
    8: "either_weak",
    9: "both_weak",
    10: "new_weak",
    11: "persist_weak",
    12: "group_weak",
    13: "breakdown",
    14: "own_unsealed",
    15: "own_failed",
    25: "role_panic",
    26: "leader_soft",
    27: "soft_flex",
    28: "soft_followers",
    34: "group_fade",
    43: "group_panic",
}
BITS = np.array(
    [F[DIRECT[k]] if k in DIRECT else 0 for k in range(len(SELLS))], np.int64
)
CAUSES = (
    "未触发",
    "P01普通卖点",
    "P01回撤",
    "P01到期",
    "新增条件",
    "延长后退出",
    "替代规则到期",
    "资格失效",
)
# 角色信号的命名位，直接用于编译内核。禁止在排序或卖出入口读取未来列。
SEAL, LOST, FAIL, WEAK, STRONG, SPREAD, BREAK, CONFIRMED, CRASH = (
    F[k]
    for k in (
        "sealed",
        "lost_seal",
        "failed_touch",
        "either_weak",
        "role_strong",
        "spread",
        "breakdown",
        "group_strong",
        "role_panic",
    )
)
NUM_SELL = len(SELLS)


def choices(mode):
    return [
        (k, v)
        for k in range(len(POOLS))
        for v in range(len(BUYS))
        if mode == "standard" or v not in WIDEN
    ]


def independent(pool, buy, sell):
    """与改动后的非角色参数配对，单独估计角色的差量。"""
    buy_ctrl = {
        7: 6,
        10: 8,
        13: 11,
        14: 12,
        16: 15,
        17: 15,
        19: 18,
        21: 20,
        26: 25,
        30: 29,
    }
    b = buy_ctrl.get(
        buy, buy if buy in (6, 8, 9, 11, 12, 15, 18, 20, 25, 28, 29) else 0
    )
    s = (
        31
        if sell in (18, 47)
        else 39
        if sell == 19
        else sell
        if sell in (14, 15, 20, 21, 22, 23, 31, 39)
        else 0
    )
    return 0, b, s


@njit(cache=True)
def initial_buy(b, pct, flags, distress):
    support = bool(flags & (SEAL | STRONG))
    if b in (11, 12, 13, 14):
        low = 3.0 if b in (11, 13) else 4.5
        return pct > low and (b in (11, 12) or pct > 6.0 or support)
    if pct <= 6.0:
        return False
    if b in (6, 7, 25, 26) and pct > 9.5:
        return False
    if b == 1:
        return bool(flags & SEAL)
    if b == 2:
        return support
    if b == 3:
        return not flags & (LOST | FAIL)
    if b == 4:
        return not flags & WEAK
    if b == 5:
        return not flags & (1 << 13)
    if b == 7:
        return not flags & BREAK
    if b == 22:
        return not flags & SPREAD
    if b == 23:
        return bool(flags & SEAL) and not flags & STRONG
    if b == 24:
        return bool(flags & (1 << 16)) and not flags & WEAK
    if b == 27:
        return not flags & CRASH
    if b == 28:
        return not distress
    return True


@njit(cache=True)
def pool_key(k, role, flags, flow):
    # 首键越大越好。没有符合元素的硬门返回 -1e9；并列保留 P01 枚举顺序。
    role = max(0, role)
    if k == 0:
        return 0.0
    if k == 1:
        return 1.0 if role > 0 else 0.0
    if k == 2:
        return 0.0 if role else -1e9
    if k == 3:
        return 1.0 if (role & 3) > 0 else 0.0
    if k == 4:
        return 0.0 if role & 3 else -1e9
    if k == 5:
        return 1.0 if role & 3 == 3 else 0.0
    if k == 6:
        return 0.0 if role & (role - 1) else -1e9
    if k == 7:
        return 1.0 if role == 0 else 0.0
    if k == 8:
        return -1e9 if role else 0.0
    if k in (9, 10):
        return flow[10] * (1 if k == 9 else -1) if flow[4] >= 4 else -1.0
    if k == 11:
        return 1.0 if (flags & SEAL) != 0 else 0.0
    if k == 12:
        return 1.0 if (flags & CONFIRMED) != 0 else 0.0
    return flow[11] if flow[5] >= 2 else -1.0


@njit(cache=True)
def plans(pairs, signals, pct, rel, flags, flow, distress, n):
    # signals 已按 T 升序、内核原键降序排好。不接触撮合结果。
    output = np.full((len(pairs), n), -1, np.int32)
    for a in range(len(pairs)):
        pool, buy = pairs[a]
        prev = -1
        best = -1e9
        for idx in range(len(signals)):
            t, j = signals[idx]
            if t != prev:
                prev = t
                best = -1e9
            code = flags[idx, 0]
            if initial_buy(buy, pct[idx], code, distress[t, j]):
                score = pool_key(pool, rel[idx, 1], code, flow[idx, 0])
                if score > best:
                    best = score
                    output[a, t] = idx
    return output


@njit(cache=True)
def decisions(signals, flags, mark, adjusted_open, adj_close, valid, delay):
    # 对延迟确认只在对应收盘读取该行。-99999 表示放弃，否则返回开盘涨幅的排除上界（基点）。
    out = np.full((len(signals), len(delay)), -99999, np.int32)
    for idx in range(len(signals)):
        t, j = signals[idx]
        for b in range(len(delay)):
            lag = delay[b]
            d = t + lag
            if d >= len(mark) or not valid[d, j]:
                continue
            sig = flags[idx, lag]
            ok = True
            if lag:
                if not np.isfinite(adj_close[d, j]):
                    continue
                pull = 0.95 - 1e-10 <= mark[d, j] / mark[t, j] <= 1.015 + 1e-10
                if b in (16, 19) and sig & BREAK:
                    ok = False
                if b in (17, 21, 30) and not sig & (SEAL | STRONG | CONFIRMED):
                    ok = False
                if b in (18, 19) and not pull:
                    ok = False
                if b in (29, 30) and not (adj_close[d, j] > adjusted_open[d, j]):
                    ok = False
            if ok:
                limit = 950
                if b in (8, 25) or (b in (10, 26) and not sig & (STRONG | SEAL)):
                    limit = 300
                if b == 9:
                    limit = 0
                out[idx, b] = limit
    return out


@njit(cache=True)
def sell_now(k, ordinary, trail, timeout, weak, hold, age, profit, bear, used):
    """普通规则增补优先保存 P01 首次触发原因。续抱版本保留硬回撤和明确时限。"""
    if k in (20, 21, 22):
        return (6 if age >= k - 19 else 0), used
    sig = weak
    stock = ordinary & 7
    if k in (18, 31, 47):
        ordinary = stock
    if k in (19, 39):
        ordinary = 0
    if k == 32 and sig & (SEAL | STRONG):
        ordinary = ordinary & ~1
    if hold:
        ordinary = 0
    if trail:
        return 2, used
    if k in (17, 30, 41, 42):
        active = (
            (k == 17 and bool(sig & (SEAL | STRONG)))
            or (k == 30 and profit > 0 and bool(sig & SEAL))
            or (k == 41 and bool(sig & CONFIRMED))
            or (k == 42 and bool(sig & STRONG))
        )
        if used or ordinary or timeout:
            if active and (not profit < -0.05) and age < (8 if k == 30 else 6):
                return 0, True
            if used:
                return 5, True
    if timeout:
        return 3, used
    if k in (16, 40, 45) and ordinary and not used:
        protected = (
            (k == 16 and sig & (SEAL | STRONG))
            or (k == 40 and sig & SPREAD)
            or (k == 45 and sig & SEAL)
        )
        if protected and profit > -0.05:
            return 0, True
    if ordinary:
        return 1, used
    if sig & BITS[k]:
        return 4, used
    if (
        (k == 18 and sig & BREAK)
        or (k == 19 and sig & WEAK)
        or (k == 23 and (profit >= 0.08 - 1e-10 or profit <= -0.05 + 1e-10))
        or (k == 24 and profit > 0 and sig & WEAK)
        or (k == 29 and sig & (1 << 2) and sig & WEAK)
        or (k == 33 and profit < 0 and sig & WEAK)
        or (k == 35 and sig & (1 << 20) and sig & WEAK)
        or (k == 36 and sig & (LOST | FAIL))
        or (k == 37 and sig & (LOST | FAIL | (1 << 11)))
        or (k == 38 and sig & (CRASH | LOST))
        or (k == 44 and sig & ((1 << 24) | (1 << 25)))
        or (k == 46 and bear and sig & WEAK)
        or (k == 47 and sig & (1 << 5))
    ):
        return 4, used
    return 0, used


@njit(cache=True)
def sell_dates(signals, flags, ordinary, holds, market_only, gaps, aopen, close, bear):
    """提取第一条可观察的收盘退出指令。不得在信号触发之前使用它的未来日期。"""
    nt = len(close)
    cue = np.full((len(signals), 3, NUM_SELL), nt, np.int32)
    why = np.zeros_like(cue)
    for idx in range(len(signals)):
        t, j = signals[idx]
        for delay in range(3):
            entry = t + 1 + delay
            if entry >= nt or gaps[entry, j] >= 950:
                continue
            temp = np.zeros(NUM_SELL, np.bool_)
            active = NUM_SELL
            peak = 0.0
            for d in range(entry, min(nt, entry + LENGTH)):
                mask = ordinary[d, j]
                if mask < 0:
                    raise ValueError("缺少可成交候选的当日原卖点")
                if market_only:
                    mask = mask & 7
                suppress = holds[d, j]
                if np.isfinite(close[d, j]):
                    peak = max(peak, close[d, j])
                trail = peak > 0 and close[d, j] <= peak * 0.95 + 1e-10 and not suppress
                timeout = d - entry >= 3 and not suppress
                profit = close[d, j] / aopen[entry, j] - 1
                for k in range(NUM_SELL):
                    if cue[idx, delay, k] != nt:
                        continue
                    reason, used = sell_now(
                        k,
                        mask,
                        trail,
                        timeout,
                        flags[idx, d - t],
                        suppress,
                        d - entry + 1,
                        profit,
                        bear[d, j],
                        temp[k],
                    )
                    temp[k] = used
                    if reason:
                        cue[idx, delay, k] = d
                        why[idx, delay, k] = reason
                        active -= 1
                if active == 0:
                    break
            if active and entry + LENGTH <= nt:
                raise ValueError("探针观察期不足")
    return cue, why
