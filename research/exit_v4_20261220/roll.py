"""分批局部规则按每轮可见的价格和已清仓交易重选。在新日期开始前固定当轮参数。"""

from itertools import product

import numpy as np
import pandas as pd

from . import bridge, joint, sequence, suite
from . import compact as co
from . import design as d
from . import engine as e

PIN = "1a7ef8181e147fb09fad5e5618adea5eb2d07cbb722b385352adba7547de1266"
FIELDS = [*joint.KEYS, "family", "weight"]
WAYS = ("all", "seven", "shared")


def model(q):
    return joint.model(q.family, *[int(q[k]) for k in (*joint.KEYS, "weight")])


def parameters():
    frame = pd.DataFrame(
        [
            v
            for v in product(
                (4, 5, 7),
                (7, 8, 9),
                (3, 4, 5),
                (2, 3, 4),
                joint.SPLITS,
                range(3),
                d.FAMILY,
                range(6),
            )
            if v[0] != v[1]
        ],
        columns=FIELDS,
    )
    assert len(frame) == 18144
    rules = [
        joint.model(p[6], *p[:6], p[7])
        for p in frame.itertuples(index=False, name=None)
    ]
    bank = {}
    frame["id"] = [bank.setdefault(p, len(bank)) for p in rules]
    assert len(bank) == 16128
    return frame, list(bank)


def rejected(t, lo, job, tr, top):
    # 每个账户只从训练段已经完整清仓的行情中选出拒绝日。按批重建整个账户，无效索引不得回绕。
    book, keys, weights = job
    paths = []
    for start in range(0, len(keys), 256):
        picks = top[start : start + 256]
        event = np.zeros((len(picks), len(t.day), 4), np.int32)
        x, y = np.where(picks >= 0)
        event[x, lo + picks[x, y], 0] = -1
        current = book, keys[start : start + len(picks)], weights
        paths.append(co.evaluate(t, lo, current, tr, "matched", event)[0])
    return np.concatenate(paths, axis=0)


def run_window(env, spec, bank, window):
    start, stop = d.b.WINDOWS[window]
    lo, hi = env.t.day.searchsorted([start, stop])
    t = sequence.truncate(env.t, hi)
    tr = d.atr(t)
    np.testing.assert_array_equal(env.tr[:hi], tr)
    assert t.day[-1] < stop <= d.b.EFFECTIVE[window]
    job = co.packs(t, bank)
    modes = (
        "matched",
        "direct",
        "five",
        "directFive" if window == "early" else "joint",
        "late",
    )
    values = []
    for mode in modes:
        stats, ix = co.evaluate(t, lo, job, tr, mode)
        if mode == "matched":
            top = ix.copy()
        values.append(stats)
    values.append(rejected(t, lo, job, tr, top))
    vals = np.stack(values)
    refs = {k: bank.index(joint.model(k, split=0)) for k in d.FAMILY}
    use = spec.id.to_numpy()
    compare = spec.family.map(refs).to_numpy()
    rel = vals[:, use, 0] - vals[:, compare, 0]
    frame = spec.copy()
    frame["window"] = window
    frame["last"] = t.day[-1]
    frame["earliest"] = t.day[lo]
    frame["applies"] = d.b.EFFECTIVE[window]
    frame["robust"] = rel.mean(0) * 0.5 + rel.min(0) * 0.3 + rel[0] * 0.2
    frame["eligible"] = vals[:, use, 4].min(0) * 242 >= (hi - lo) * 8
    for i, name in enumerate(co.FIELDS):
        frame[name] = vals[0, use, i]
    frame["rejected"] = vals[-1, use, 1]
    for j in range(3):
        day = top[use, j]
        frame[f"removed{j + 1}"] = np.where(day >= 0, t.day[lo + np.maximum(day, 0)], 0)
    grouped = frame.groupby(joint.KEYS, sort=False, as_index=False).agg(
        valid=("eligible", "min"),
        count=("family", "size"),
        average=("robust", "mean"),
        low=("robust", "min"),
    )
    assert grouped["count"].eq(12).all()
    valid = grouped.valid & grouped.split.isin((25, 50, 75))
    shared = grouped[valid].sort_values(
        ["average", "low"], ascending=False, kind="stable"
    )
    picks = []
    for family in d.FAMILY:
        this = frame.family.eq(family)
        okay = this & frame.eligible
        center = (
            this
            & frame.fast.eq(5)
            & frame.slow.eq(7)
            & frame.watch.eq(4)
            & frame.lookback.eq(3)
            & frame.weight.eq(1)
            & frame.quote.eq(0)
        )
        assert this.sum() == 9072 and center.sum() == 7
        for kind in WAYS:
            if kind == "shared":
                count = len(shared)
                if count:
                    mask = okay & frame.weight.eq(1)
                    for k in joint.KEYS:
                        mask &= frame[k].eq(shared.iloc[0][k])
                    assert mask.sum() == 1
                    r = frame[mask].iloc[0]
            else:
                subset = frame[okay & (center if kind == "seven" else True)]
                count = len(subset)
                if count:
                    r = frame.loc[subset.robust.idxmax()]
            if not count:
                r = frame[center & frame.split.eq(0)].iloc[0]
            p = model(r)
            idn = int(r.id)
            assert p == bank[idn]
            # 用全量行情但在截止日前停止，再与截断训练、同一批漏单的快速账对照。
            for i, mode in enumerate((*modes, "matched")):
                gone = e.blank(env.t)
                if i == len(modes):
                    days = top[idn]
                    gone[lo + days[days >= 0], 0] = -1
                g, m, _, _ = env.pair(p, start, mode, gone, cut=stop)
                assert g.index[-1] == t.day[-1]
                if i == len(modes):
                    assert not g.bought.to_numpy()[days[days >= 0]].any()
                names = ["gain", "dd", "win", "n", "sharpe", "vol"]
                np.testing.assert_allclose(
                    [m[v] for v in names], vals[i, idn, 1:7], atol=1e-9, rtol=1e-9
                )
            picks.append(
                dict(kind=kind, choices=count, fallback=int(not count), **r.to_dict())
            )
    return frame, picks


def policies(picks):
    bank = {}
    for (family, kind), rows in picks.groupby(["family", "kind"], sort=False):
        schedule = {int(r.applies): model(r) for _, r in rows.iterrows()}
        assert list(schedule) == list(d.b.EFFECTIVE.values())
        bank[f"L_{family}_{kind}_walk"] = schedule
        bank[f"L_{family}_{kind}_frozen"] = schedule[d.b.G]
    assert len(bank) == 12
    return bank


def attach(env):
    d.verify("ROLL_PLAN.md", PIN)
    joint.attach(env)
    book = policies(suite.table("selected", "roll"))
    env.policy.update(book)
    return book


def run(env):
    d.verify("ROLL_PLAN.md", PIN)
    d.verify("JOINT_PLAN.md", joint.PIN)
    spec, bank = parameters()
    rows, frames = [], []
    for window in d.b.EFFECTIVE:
        data, selected = run_window(env, spec, bank, window)
        rows.extend(selected)
        frames.append(data)
        print("顺序重选", window, len(spec), flush=True)
    # 规则构造顺序只在选择后核对，训练不读取先前全样本排名。
    pd.testing.assert_frame_equal(
        spec, suite.table("surface", "joint")[list(spec.columns)], check_dtype=False
    )
    picks = pd.DataFrame(rows)
    book = policies(picks)
    out, packed = bridge.ledgers(env, book, multi=True)
    out.update(selected=picks, surface=pd.concat(frames, ignore_index=True))
    out.update(sequence.plan_checks(env, out["annual"], book))
    out["prefix"] = sequence.clock_checks(env, book)
    out.update(sequence.cold(env, (*d.OLD, *book)))
    return out, {*packed, "surface", "restarts"}
