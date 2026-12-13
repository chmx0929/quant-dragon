"""锁定信号当时的同一轮角色关系。检测封板、触板回落、转弱和广度时剔除交易股。"""

from __future__ import annotations

from types import SimpleNamespace
import numpy as np
from numba import njit

from research.concept_roles.rotation import pools
from .capture import LENGTH

FLAGS = (
    "observed_leader",
    "sealed",
    "no_seal",
    "lost_seal",
    "failed_touch",
    "leader_weak",
    "anchor_weak",
    "flex_weak",
    "followers_weak",
    "either_weak",
    "both_weak",
    "new_weak",
    "persist_weak",
    "group_weak",
    "group_strong",
    "role_strong",
    "broad",
    "breakdown",
    "protected_lead",
    "spread",
    "own_failed",
    "own_unsealed",
    "leader_new",
    "leader_soft",
    "soft_flex",
    "soft_followers",
    "role_panic",
    "role_ok",
    "group_panic",
    "group_fade",
    "group_ok",
    "own_sealed",
)
F = {name: 1 << i for i, name in enumerate(FLAGS)}
WINDOWS = ((1, 120), (1, 20), (1, 60), (1, 250), (0, 120))


def registry(p, source, shuffle=-1):
    w, r = pools.load(p, source)
    size = (len(w), int(w.n.max()))
    members = np.full(size, -1, np.int32)
    masks = np.zeros(size, np.int16)
    for row in w.itertuples():
        members[row.wave, : row.n] = row.members
    # 每个成员同一轮只有一份位掩码。按波段分块匹配，保留重叠。
    waves = r.wave.to_numpy(np.int32)
    js = r.j.to_numpy(np.int32)
    for lo in range(0, len(r), 50000):
        a = waves[lo : lo + 50000]
        found = members[a] == js[lo : lo + 50000, None]
        if not np.all(found.sum(axis=1) == 1):
            raise ValueError("某只股票不在当时的同涨群或重复出现")
        masks[a, found.argmax(axis=1)] = r["mask"].to_numpy(np.int16)[lo : lo + 50000]
    if shuffle >= 0:
        gen = np.random.default_rng(shuffle)
        for idx, n in enumerate(w.n):
            gen.shuffle(masks[idx, :n])
    invalid = np.maximum.accumulate(
        np.where(p.suitable, -1, np.arange(len(p.days), dtype=np.int32)[:, None]),
        axis=0,
    )
    return SimpleNamespace(
        w=w,
        cols=members,
        mask=masks,
        invalid=invalid,
        times=w.confirm_idx.to_numpy(np.int32),
        source=source,
    )


@njit(cache=True)
def relations(members, masks, times, invalid, signals, delay, max_age):
    """优先最近角色关系，若无则取最近普通成员关系。同日多角优先，再取较早编号。"""
    n, m = invalid.shape
    was = np.full(m, -1, np.int32)
    named = np.full(m, -1, np.int32)
    identity = np.zeros(m, np.int16)
    strength = np.zeros(m, np.int16)
    result = np.full((len(signals), 3), -1, np.int32)
    k = 0
    for idx in range(len(signals)):
        t, j = signals[idx, 0], signals[idx, 1]
        while k < len(times) and times[k] <= t - delay:
            for a in range(members.shape[1]):
                c = members[k, a]
                if c < 0:
                    break
                if was[c] < 0 or times[was[c]] < times[k]:
                    was[c] = k
                role = masks[k, a]
                if role:
                    many = 0
                    for bit in range(4):
                        many += int((role & (1 << bit)) > 0)
                    if named[c] < 0 or times[named[c]] < times[k] or many > strength[c]:
                        named[c] = k
                        strength[c] = many
                        identity[c] = role
            k += 1
        event = named[j]
        if event >= 0 and times[event] > invalid[t, j] and t - times[event] <= max_age:
            result[idx, 0], result[idx, 1], result[idx, 2] = (
                event,
                identity[j],
                t - times[event],
            )
        else:
            other = was[j]
            if (
                other >= 0
                and times[other] > invalid[t, j]
                and t - times[other] <= max_age
            ):
                result[idx, 0], result[idx, 1], result[idx, 2] = (
                    other,
                    0,
                    t - times[other],
                )
    return result


def prices(p):
    # 涨跌率按对应日因子，涨停只对照交易所原价边界。首日之前缺官方上限时保留未知。
    actual = p.available & p.bounded & np.isfinite(p.ret)
    state = np.zeros(p.valid.shape, np.int8)
    state[actual] = 1
    state[actual & (p.high >= p.ceiling - 1e-8)] = 2
    state[actual & (p.close >= p.ceiling - 1e-8)] = 3
    return state


@njit(cache=True)
def measure(t, own, event, cols, masks, times, invalid, state, ret, minimum, fall):
    # 龙头、中军、弹性、小弟、同涨群全体、弹性或小弟并集。
    n = np.zeros(6, np.int32)
    down = np.zeros(6, np.int32)
    up = np.zeros(6, np.int32)
    total = np.zeros(6)
    sealed = failed = 0
    codes = 0
    if event >= 0 and t >= times[event]:
        for a in range(cols.shape[1]):
            j = cols[event, a]
            if j < 0:
                break
            if j == own or not state[t, j] or invalid[t, j] >= times[event]:
                continue
            role = masks[event, a]
            if role & 1:
                sealed += int(state[t, j] == 3)
                failed += int(state[t, j] == 2)
            for k in range(6):
                if k < 4 and not role & (1 << k):
                    continue
                if k == 5 and not role & 12:
                    continue
                n[k] += 1
                x = ret[t, j]
                total[k] += x
                down[k] += int(x < -1e-10)
                up[k] += int(x > 1e-10)
    avg = np.zeros(6)
    for k in range(6):
        if n[k]:
            avg[k] = total[k] / n[k]
    if n[0]:
        codes |= 1
        if sealed:
            codes |= 1 << 1
        else:
            codes |= 1 << 2
            if failed:
                codes |= 1 << 4
        if avg[0] <= -0.01 + 1e-10 and down[0] * 2 >= n[0]:
            codes |= 1 << 5
        if avg[0] < -1e-10:
            codes |= 1 << 23
    if n[1] and avg[1] <= -0.01 + 1e-10 and down[1] * 2 >= n[1]:
        codes |= 1 << 6
    for k in (2, 3):
        if n[k] >= minimum and down[k] * 5 >= n[k] * 3 and avg[k] <= -fall + 1e-10:
            codes |= 1 << (k + 5)
        if n[k] >= minimum and avg[k] < -1e-10 and down[k] * 2 > n[k]:
            codes |= 1 << (k + 22)
    if codes & ((1 << 7) | (1 << 8)):
        codes |= 1 << 9
    if codes & (1 << 7) and codes & (1 << 8):
        codes |= 1 << 10
    if n[4] >= 4:
        codes |= 1 << 30
        if down[4] * 5 >= n[4] * 3 and avg[4] <= -fall + 1e-10:
            codes |= 1 << 13
        if up[4] * 5 >= n[4] * 3 and avg[4] >= 0.01 - 1e-10:
            codes |= 1 << 14
        if down[4] * 4 >= n[4] * 3 and avg[4] <= -0.025 + 1e-10:
            codes |= 1 << 28
    if n[5] >= minimum:
        codes |= 1 << 27
        if up[5] * 5 >= n[5] * 3 and avg[5] >= 0.01 - 1e-10:
            codes |= 1 << 15
        if down[5] * 4 >= n[5] * 3 and avg[5] <= -0.025 + 1e-10:
            codes |= 1 << 26
    if n[4] >= 4 and up[4] * 2 >= n[4]:
        codes |= 1 << 16
    if codes & (1 << 1) and not codes & (1 << 9):
        codes |= 1 << 18
    if codes & (1 << 1) and codes & (1 << 15):
        codes |= 1 << 19
    if state[t, own] == 2:
        codes |= 1 << 20
    if state[t, own] in (1, 2):
        codes |= 1 << 21
    if state[t, own] == 3:
        codes |= 1 << 31
    return codes, n, avg, sealed, failed


@njit(cache=True)
def behavior(signals, relation, cols, masks, times, invalid, state, ret, minimum, fall):
    # 第 0 日为 P01 收盘信号，1、2 日可作延迟确认，此后逐日更新到最长观察期。
    flags = np.zeros((len(signals), LENGTH + 3), np.int64)
    info = np.zeros((len(signals), LENGTH + 3, 14))
    for i in range(len(signals)):
        start, own = signals[i, :2]
        event = relation[i, 0]
        prior = measure(
            start - 1,
            own,
            event,
            cols,
            masks,
            times,
            invalid,
            state,
            ret,
            minimum,
            fall,
        )[0]
        for u in range(min(LENGTH + 3, len(ret) - start)):
            t = start + u
            codes, n, avg, seals, failed = measure(
                t, own, event, cols, masks, times, invalid, state, ret, minimum, fall
            )
            if prior & (1 << 1) and codes & (1 << 2):
                # 必须至少一位昨天封板的龙头今天实际有报价，停牌不能当作开板。
                for a in range(cols.shape[1]):
                    c = cols[event, a]
                    if c < 0:
                        break
                    if (
                        c != own
                        and masks[event, a] & 1
                        and state[t - 1, c] == 3
                        and state[t, c]
                        and invalid[t, c] < times[event]
                    ):
                        codes |= 1 << 3
                        break
            if (codes & (1 << 1)) and (prior & (1 << 2)):
                codes |= 1 << 22
            if codes & (1 << 9):
                if prior & (1 << 9):
                    codes |= 1 << 12
                elif prior & (1 << 27):
                    codes |= 1 << 11
            if codes & (1 << 3) or codes & (1 << 4) or codes & (1 << 9):
                codes |= 1 << 17
            if codes & (1 << 13) and prior & (1 << 14):
                codes |= 1 << 29
            flags[i, u] = codes
            info[i, u, :6] = n
            info[i, u, 6:12] = avg
            info[i, u, 12] = seals
            info[i, u, 13] = failed
            prior = codes
    return flags, info


def context(p, reg, signals, delay=1, max_age=120, minimum=2, fall=0.01):
    if (signals[1:, 0] < signals[:-1, 0]).any() or delay < 0:
        raise ValueError("按日推进或时点不合法")
    rel = relations(reg.cols, reg.mask, reg.times, reg.invalid, signals, delay, max_age)
    flags, flow = behavior(
        signals,
        rel,
        reg.cols,
        reg.mask,
        reg.times,
        reg.invalid,
        prices(p),
        p.ret,
        minimum,
        fall,
    )
    return SimpleNamespace(rel=rel, flags=flags, flow=flow)
