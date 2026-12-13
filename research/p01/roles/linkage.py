"""并发多轮、昨日关联、每日更新关联与固定一轮。保持 P01 原买单或 5.5% 买点。"""

from __future__ import annotations

from itertools import product
import numpy as np
import pandas as pd
from numba import njit

from research.concept_roles.rotation.common import END, POOLS, panel, save
from .capture import DEST, LENGTH
from . import stress, portfolio, policy, group, study

FOLDER = DEST / "linkage"
DEPTH = 3


def alternate(x):
    """先列本股曾承担角色的各轮，再列其余成员轮。不同波段的角色身份不能合并。"""
    p, r = x.p, x.reg
    seen = [[] for _ in p.codes]
    events = np.full((len(x.ids), DEPTH, 3), -1, np.int32)
    wave = 0
    for k, (t, j) in enumerate(x.ids):
        while wave < len(r.times) and r.times[wave] < t:
            for col, c in enumerate(r.cols[wave]):
                if c < 0:
                    break
                m = int(r.mask[wave, col])
                seen[c].append((int(m == 0), -r.times[wave], -m.bit_count(), wave, m))
            wave += 1
        rows = []
        groups = []
        for item in reversed(seen[j]):
            if -item[1] <= r.invalid[t, j] or t + item[1] > 120:
                break
            rows.append(item)
        for _, negative, _, i, mask in sorted(rows):
            members = set(r.cols[i]) - {-1, j}
            # 高度重叠的重复波段只给一次投票机会。
            if any(
                2 * len(members & others) >= len(members | others) for others in groups
            ):
                continue
            events[k, len(groups), :] = i, mask, t + negative
            groups.append(members)
            if len(groups) == DEPTH:
                break
    if not np.array_equal(events[:, 0], x.obs.rel):
        raise ValueError("第一轮关联不能还原基准")
    return events


def rolling(x, lag):
    """按观测日推进，lag=0 可以用该收盘新确认事件，lag=1 最晚只能用上一收盘。"""
    p, r = x.p, x.reg
    t = x.ids[:, 0, None] + np.arange(LENGTH + 1)
    valid = t < len(p.days)
    sequence = np.stack(
        [t[valid], np.broadcast_to(x.ids[:, 1, None], t.shape)[valid]], axis=-1
    ).astype(np.int32)
    order = np.argsort(sequence[:, 0], kind="stable")
    rel = group.relations(r.cols, r.mask, r.times, r.invalid, sequence[order], lag, 120)
    out = np.full(t.shape, -1, np.int32)
    out[valid] = rel[np.argsort(order), 0]
    return out


@njit(cache=True)
def fixed_or_rolling(ids, events, cols, masks, times, invalid, state, ret):
    flags = np.zeros(events.shape, np.int64)
    for i in range(len(ids)):
        t, j = ids[i]
        for age in range(events.shape[1]):
            d = t + age
            g = events[i, age]
            if d >= len(ret) or g < 0:
                continue
            if times[g] > d:
                raise ValueError("未确认事件")
            value, n, _, _, _ = group.measure(
                d, j, g, cols, masks, times, invalid, state, ret, 2, 0.01
            )
            # 有两只可用弹性或两只小弟才可认为观察到“没有弱”。
            if n[2] >= 2 or n[3] >= 2:
                value |= 1 << 32
            flags[i, age] = value
    return flags


def flags(x):
    p, r = x.p, x.reg
    state = group.prices(p)

    def compute(g):
        return fixed_or_rolling(
            x.ids, g, r.cols, r.mask, r.times, r.invalid, state, p.ret
        )

    triple = alternate(x)
    many = np.stack(
        [
            compute(np.repeat(triple[:, k, 0, None], LENGTH + 1, axis=1))
            for k in range(DEPTH)
        ]
    )
    # 同一波内各角色集合可重叠；只根据该波是否满足条件投一票。
    known = (many & (1 << 32)) != 0
    weak = (many & policy.WEAK) != 0
    leads = (many & group.F["observed_leader"]) != 0
    not_sealed = (many & group.F["no_seal"]) != 0

    def majority(yes, present):
        return 2 * yes.sum(axis=0) > present.sum(axis=0)

    fresh = rolling(x, 0)
    prior = rolling(x, 1)
    primary = many[0]
    if not np.array_equal(weak[0], (x.obs.flags[:, : LENGTH + 1] & policy.WEAK) != 0):
        raise ValueError("固定一轮走弱状态不同")
    result = {
        "observed": weak[0],
        "two_or_more": weak.sum(axis=0) >= 2,
        "any": weak.any(axis=0),
        "majority": majority(weak, known),
        "new": (x.obs.flags[:, : LENGTH + 1] & group.F["new_weak"]) != 0,
        "prior_rolling": (compute(prior) & policy.WEAK) != 0,
        "same_close_rolling": (compute(fresh) & policy.WEAK) != 0,
        "majority_unsealed": majority(not_sealed, leads),
        "lead_plus_weak": not_sealed[0] & weak[0],
        "lead_or_weak": not_sealed[0] | weak[0],
        "all_weak": (weak.sum(axis=0) == known.sum(axis=0)) & known.any(axis=0),
        "leader_confirmed_failure": (primary & group.F["failed_touch"] != 0)
        | ((x.obs.flags[:, : LENGTH + 1] & group.F["lost_seal"]) != 0),
    }
    return result, dict(
        first=int((triple[:, 0, 0] >= 0).sum()),
        second=int((triple[:, 1, 0] >= 0).sum()),
        third=int((triple[:, 2, 0] >= 0).sum()),
        n=len(x.ids),
    )


def main():
    study.check_lock()
    FOLDER.mkdir(exist_ok=True)
    p = panel(END)
    a = portfolio.make_inputs(p, END)
    outcomes, counts = [], {}
    for src in POOLS:
        x = portfolio.setup(p, a, group.registry(p, src), "standard")
        signals, counts[src] = flags(x)
        for buy, method, (key, w) in product(
            ("original", "limited", "lower"), (0, 1), signals.items()
        ):
            plan = stress.first(
                x, 6.0 if buy != "lower" else 5.5, 999.0 if buy == "original" else 9.5
            )
            result = stress.evaluate(
                x,
                plan,
                stress.tune_exit(x, a, w, method=method),
                950 if buy == "original" else 300,
            )
            outcomes.append(
                dict(
                    source=src,
                    buy=buy,
                    method=("replace", "add")[method],
                    signal=key,
                    **result,
                )
            )
    pd.DataFrame(outcomes).to_csv(
        FOLDER / "comparison.csv", index=False, encoding="utf-8-sig"
    )
    save(FOLDER / "observations.json", counts)
    print(counts)


if __name__ == "__main__":
    main()
