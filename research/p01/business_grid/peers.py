"""价格联动库独立重建。每一行的角色归属在原信号日锁定，持有期间不再关联。"""

import pickle
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from numba import njit

from engine import v7_peer as vp
from research.p01.roles import group

from .settings import OUT, check, require

BOOKS = {
    "base": (60, 0.30, 30, 4, 2),
    "quick": (40, 0.25, 20, 3, 1),
    "long": (80, 0.35, 40, 5, 3),
}


def load_panel():
    with (OUT / "panel.pkl").open("rb") as f:
        return pickle.load(f)


def waves_for(p, base, book):
    if book == "base":
        return base
    path = OUT / f"waves_{book}.pkl"
    if path.exists():
        with path.open("rb") as f:
            return pickle.load(f)
    win, corr, size, _, _ = BOOKS[book]
    # v7_peer 从配置导入只读常量。仅在独立研究进程内临时设建库窗口，不改线上文件。
    with patch.multiple(vp, WINDOW=win, MIN_CORR=corr, MAX_SIZE=size):
        waves = vp.detect(p)
    with path.open("wb") as f:
        pickle.dump(waves, f, protocol=5)
    return waves


def registry(p, waves):
    cols = np.full((len(waves), max(len(w.members) for w in waves)), -1, np.int32)
    masks = np.zeros_like(cols, np.int16)
    times = np.array([w.confirmed for w in waves], np.int32)
    for w in waves:
        cols[w.wave, : len(w.members)] = w.members
        masks[w.wave, : len(w.masks)] = w.masks
    invalid = np.maximum.accumulate(
        np.where(p.suitable, -1, np.arange(len(p.days), dtype=np.int32)[:, None]),
        axis=0,
    )
    return SimpleNamespace(cols=cols, mask=masks, times=times, invalid=invalid)


@njit(cache=True)
def tune_flags(
    signals,
    rel,
    flags,
    cols,
    masks,
    times,
    invalid,
    state,
    ret,
    strong_n,
    weak_n,
    share,
    move,
):
    """独立改变强群人数、避弱人数、广度和幅度，更新依赖它们的派生条件。"""
    for i in range(len(signals)):
        t, own = signals[i]
        wave = rel[i, 0]
        if wave < 0:
            continue
        prev = 0
        for u in range(-1, min(flags.shape[1], len(ret) - t)):
            d = t + u
            n = np.zeros(4, np.int32)
            up = np.zeros(4, np.int32)
            down = np.zeros(4, np.int32)
            sums = np.zeros(4)
            for a, j in enumerate(cols[wave]):
                if j < 0:
                    break
                if j == own or not state[d, j] or invalid[d, j] >= times[wave]:
                    continue
                bit = masks[wave, a]
                for z in range(4):
                    if z == 1 and not bit & 4:
                        continue
                    if z == 2 and not bit & 8:
                        continue
                    if z == 3 and not bit & 12:
                        continue
                    x = ret[d, j]
                    n[z] += 1
                    up[z] += int(x > 1e-10)
                    down[z] += int(x < -1e-10)
                    sums[z] += x
            f = 0 if u < 0 else flags[i, u]
            for bit in (7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 27, 29, 30):
                f &= ~(1 << bit)
            for z in range(4):
                if n[z] < (strong_n if z == 0 else weak_n):
                    continue
                avg = sums[z] / n[z]
                if z == 0 or z == 3:
                    f |= 1 << (30 if z == 0 else 27)
                    if up[z] >= n[z] * share and avg >= move - 1e-10:
                        f |= 1 << (14 if z == 0 else 15)
                if z <= 2 and down[z] >= n[z] * share and avg <= -move + 1e-10:
                    f |= 1 << (13 if z == 0 else z + 6)
            if n[0] >= strong_n and up[0] * 2 >= n[0]:
                f |= 1 << 16
            if f & 384:
                f |= 1 << 9
                if f & 384 == 384:
                    f |= 1 << 10
                if prev & (1 << 9):
                    f |= 1 << 12
                elif prev & (1 << 27):
                    f |= 1 << 11
            if f & 2 and not f & 512:
                f |= 1 << 18
            if f & 2 and f & (1 << 15):
                f |= 1 << 19
            if f & (8 | 16 | 512):
                f |= 1 << 17
            if f & (1 << 13) and prev & (1 << 14):
                f |= 1 << 29
            if u >= 0:
                flags[i, u] = f
            prev = f


def measure(p, reg, signals, minimum=2, strong=4, age=120, share=0.60, move=0.01):
    obs = group.context(p, reg, signals, max_age=age, minimum=minimum, fall=move)
    if (strong, share, move) != (4, 0.60, 0.01):
        tune_flags(
            signals,
            obs.rel,
            obs.flags,
            reg.cols,
            reg.mask,
            reg.times,
            reg.invalid,
            group.prices(p),
            p.ret,
            strong,
            minimum,
            share,
            move,
        )
    linked = obs.rel[:, 0] >= 0
    require(
        (obs.rel[linked, 2] >= 1).all() and (obs.rel[linked, 2] <= age).all(),
        "使用了未确认或超龄角色",
    )
    return obs


def main():
    check()
    p, base = load_panel()
    for book in BOOKS:
        waves = waves_for(p, base, book)
        print("waves", book, len(waves), flush=True)


def prepare(p, base, df, book):
    signals = df[["t", "j"]].to_numpy(dtype=np.int32)
    reg = registry(p, waves_for(p, base, book))
    strong, weak = BOOKS[book][-2:]
    obs = measure(p, reg, signals, weak, strong)
    if book == "base":
        direct = vp.Book(p, base)
        for i in np.flatnonzero(
            df.setup
            & df.online
            & (df.pct > 5.5)
            & (df.pct <= 9.5)
            & (df["tail"] <= 0.75)
            & (df.score >= 40)
            & (df["count"] >= 50)
            & (df.mv <= 800)
            & (df.amount >= 1)
            & ((df["align"] & 1) > 0)
        ):
            t, j = signals[i]
            day, code = p.days[t], p.codes[j]
            lock = direct.link(day, code)
            peer = direct.measure(day, code, lock)
            require(
                (lock["wave"] if lock else -1) == obs.rel[i, 0]
                and peer["strong"] == bool(obs.flags[i, 0] & 16384)
                and peer["weak"] == bool(obs.flags[i, 0] & 512),
                "角色观测与线上不符",
            )
    return obs


if __name__ == "__main__":
    main()
