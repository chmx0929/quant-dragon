"""P01 日线价格联动。只读截至交易日的原价面板，独立于展示名单和研究文件。

rotation-v3 的线上实现。按 4、10、20 日顺序确认，限额和去重依赖连续历史，
不可仅截取最近 120 日冷启动。全库验收逐波比较成员顺序和全部角色位。
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import math

import numpy as np
from threadpoolctl import threadpool_limits

from config.roles_online import (
    BURSTS,
    FIRST,
    MAX_AGE,
    MAX_SIZE,
    MIN_CORR,
    MOVE,
    NAMES,
    SHARE,
    STRONG_N,
    WEAK_N,
    WINDOW,
)


def assign(records, move):
    """输入增长率用小数。每股一条统计，返回每股角色位掩码，0 表示没有角色。

    first 为收盘涨幅首次达到 max(3%, 行情涨幅的一半) 的日期。起点日不计。
    surge 为波段最大单日收盘涨幅，avg_amt 为起点前 20 日完整报价的日均成交额。
    """
    n = len(records)
    if n < 3 or not math.isfinite(move) or move <= 0:
        return [0] * n
    if len({r["code"] for r in records}) != n:
        raise ValueError("同一轮不可重复统计同一证券")

    def threshold(field, prop):
        values = sorted((r[field] for r in records), reverse=True)
        return values[math.ceil(n * prop) - 1]

    leader = threshold("gain", 0.10)
    anchor = threshold("avg_amt", 0.15)
    flex = threshold("surge", 0.20)
    earliest = min(
        (r["first"] for r in records if r["first"] is not None), default=None
    )
    result = []
    for r in records:
        mask = 0
        peak, end = r["gain"], r["end_gain"]
        if peak >= max(leader, move) and end >= 0.50 * move:
            mask |= 1
        if (
            r["avg_amt"] > 0
            and r["avg_amt"] >= anchor
            and peak >= 0.65 * move
            and end >= 0.35 * move
        ):
            mask |= 2
        if (
            r["surge"] > 0
            and r["surge"] >= flex
            and peak >= 0.90 * move
            and end >= 0.35 * move
        ):
            mask |= 4
        if (
            r["first"] is not None
            and r["first"] > earliest
            and peak >= 0.75 * move
            and end >= 0.45 * move
        ):
            mask |= 8
        result.append(mask)
    return result


def normalized(x, end, length):
    """列方向归一化。必须完整覆盖行情起点当日及此前 length-1 个收益。"""
    z = x[end - length + 1 : end + 1]
    if len(z) != length:
        raise ValueError("联动预热不足")
    z = z - z.mean(axis=0)
    norm = np.sqrt((z * z).sum(axis=0))
    return np.divide(z, norm, out=np.zeros_like(z), where=norm > 1e-10).T.copy()


def neighbors(corr, width, threshold, skip=-1):
    """不使用 argpartition 的任意并列顺序。输入证券列固定按股票代码递增。"""
    cols = np.flatnonzero(corr >= threshold)
    cols = cols[cols != skip]
    if len(cols) < 6:
        return np.empty(0, dtype=int)
    return cols[np.argsort(-corr[cols], kind="stable")[:width]]


def burst_stats(p, cols, low, high, move):
    """全部数值截至 high。使用起点前的成交额给中军排序，波段中失去资格的股票不记角色。"""
    curve = p.mark[low : high + 1, cols]
    gains = curve[1:] / curve[0] - 1
    gain, end = gains.max(axis=0), gains[-1]
    surge = (curve[1:] / curve[:-1] - 1).max(axis=0)
    hit = gains >= max(0.03, move / 2) - 1e-12
    first = np.where(hit.any(axis=0), hit.argmax(axis=0) + low + 1, -1)
    avg = p.amount[low - 20 : low, cols].mean(axis=0)
    valid = p.suitable[low : high + 1, cols].all(axis=0) & p.available[high, cols]
    valid &= np.isfinite(avg) & (avg > 0) & np.isfinite(gain)
    r = [
        dict(
            code=int(cols[j]),
            gain=float(gain[j]),
            end_gain=float(end[j]),
            surge=float(surge[j]),
            avg_amt=float(avg[j]),
            first=int(first[j]) if first[j] >= 0 else None,
        )
        for j in np.flatnonzero(valid)
    ]
    if len(r) < 6:
        return []
    masks = assign(r, move)
    return [
        dict(**stat, mask=mask) for stat, mask in zip(r, masks, strict=True) if mask
    ]


@dataclass(frozen=True)
class Wave:
    wave: int
    start: int
    confirmed: int
    members: tuple[int, ...]  # 锚点在最后
    masks: tuple[int, ...]
    move: float
    breadth: float


def detect(p):
    """完整收盘后重建。构群相关性止于行情起点，确认涨幅剔除锚点。"""
    market = np.r_[np.nan, p.market[1:] / p.market[:-1] - 1]
    rx = np.where(p.available, p.ret - market[:, None], np.nan)
    occupied = np.full((len(BURSTS), len(p.codes)), -500, np.int32)
    waves = []
    with threadpool_limits(limits=1, user_api="blas"):
        for i in range(FIRST, len(p.days)):
            for k, (span, minimum, excess) in enumerate(BURSTS):
                s = i - span
                need = max(minimum, p.market[i] / p.market[s] - 1 + excess)
                gain = p.mark[i] / p.mark[s] - 1
                # 每轮锚点也计入 occupied，因此无需另记上次成为锚点的日期。
                can = (
                    p.available[i]
                    & p.available[s]
                    & (gain >= 1.6 * need)
                    & (p.amount[i] >= 50_000)
                    & (i - occupied[k] >= span)
                )
                ids = np.flatnonzero(can)
                if not len(ids):
                    continue
                ids = ids[np.argsort(-gain[ids], kind="stable")[:48]]
                prior = normalized(rx, s, WINDOW)
                scores = np.round(prior[ids] @ prior.T, 10)
                count = 0
                for score, seed in zip(scores, ids, strict=True):
                    if i - occupied[k, seed] < span:
                        continue
                    peers = neighbors(score, MAX_SIZE, MIN_CORR, seed)
                    if not len(peers):
                        continue
                    response = np.where(p.delisted[i, peers], -1.0, gain[peers])
                    move = float(response.mean())
                    breadth = float((response >= 0.5 * minimum).mean())
                    if (
                        not np.isfinite(move)
                        or move < need
                        or breadth < 0.55
                        or np.mean(i - occupied[k, peers] < span) >= 0.5
                    ):
                        continue
                    members = np.r_[peers, seed]
                    masks = {
                        r["code"]: r["mask"]
                        for r in burst_stats(p, members, s, i, move)
                    }
                    if not masks:
                        continue
                    occupied[k, members] = i
                    waves.append(
                        Wave(
                            len(waves),
                            s,
                            i,
                            tuple(members.tolist()),
                            tuple(masks.get(j, 0) for j in members),
                            move,
                            breadth,
                        )
                    )
                    count += 1
                    if count == 6:
                        break
    if not waves:
        raise ValueError("价格联动库为空，请检查原价历史和预热窗口")
    return waves


def stats(values):
    n = len(values)
    up = sum(v > 1e-10 for v in values)
    down = sum(v < -1e-10 for v in values)
    mean = float(sum(values) / n) if n else None
    return dict(
        n=n,
        up=up,
        down=down,
        mean=mean,
        strong=bool(n >= STRONG_N and up >= SHARE * n and mean >= MOVE - 1e-10),
        weak=bool(n >= WEAK_N and down >= SHARE * n and mean <= -MOVE + 1e-10),
    )


class Book:
    """内部按列索引访问。向快照写入真实代码，防止跨日新增上市改变下标。"""

    def __init__(self, p, waves=None):
        self.p = p
        self.waves = detect(p) if waves is None else waves
        self.by_code = defaultdict(list)
        for w in self.waves:
            for j, mask in zip(w.members, w.masks, strict=True):
                self.by_code[j].append((w, mask))

    def freeze(self, w):
        return dict(
            wave=w.wave,
            start=self.p.days[w.start],
            confirmed=self.p.days[w.confirmed],
            anchor=self.p.codes[w.members[-1]],
            move=w.move,
            breadth=w.breadth,
            members={
                self.p.codes[j]: mask
                for j, mask in zip(w.members, w.masks, strict=True)
            },
        )

    def link(self, day, code):
        p = self.p
        t, j = p.pos[day], p.col[code]
        best = chosen = None
        for w, mask in reversed(self.by_code[j]):
            if w.confirmed < t - MAX_AGE:
                break
            if w.confirmed >= t or not p.suitable[w.confirmed : t + 1, j].all():
                continue
            key = (bool(mask), w.confirmed, mask.bit_count(), -w.wave)
            if best is None or key > best:
                best, chosen = key, w
        return self.freeze(chosen) if chosen else None

    def measure(self, day, code, lock):
        """传入信号时已锁定的成员和掩码，持仓日不可重选。缺组不判弱。"""
        p, t = self.p, self.p.pos[day]
        group, flex, followers = [], [], []
        identity = 0
        if lock is not None:
            start = p.pos[lock["confirmed"]]
            identity = lock["members"][code]
            if start >= t:
                raise ValueError("不能使用当日或未来确认的角色")
            for other, mask in lock["members"].items():
                if other == code:
                    continue
                j = p.col[other]
                if not (
                    p.available[t, j]
                    and p.bounded[t, j]
                    and np.isfinite(p.ret[t, j])
                    and p.suitable[start : t + 1, j].all()
                ):
                    continue
                r = float(p.ret[t, j])
                group.append(r)
                if mask & 4:
                    flex.append(r)
                if mask & 8:
                    followers.append(r)
        g, f, s = map(stats, (group, flex, followers))
        return dict(
            group=g,
            flex=f,
            followers=s,
            strong=g["strong"],
            weak=f["weak"] or s["weak"],
            mask=identity,
            roles=[name for i, name in enumerate(NAMES) if identity & (1 << i)],
        )
