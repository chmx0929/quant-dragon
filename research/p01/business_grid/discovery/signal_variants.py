"""重列观察信号并复算排名，保留持仓和卖点规则。对相同模板的未变部分复用分数。"""

import numpy as np
import pandas as pd
from numba import njit
from types import SimpleNamespace
from . import (
    catalog_speed as fast,
    signal_kernel as sk,
    signal_history as sh,
    signal_ranks as sr,
    signal_transfer as st,
    signal_audit as sa,
    signal_switch as sw,
)
from ..settings import require

DIR = sa.DIR.parent / "alternatives"
PERIODS = (480, 120, 240, 0)


def changes(src, keep):
    active = src.book.iloc[keep].reset_index(drop=True)
    return src.replacing([(p[keep], s[keep]) for p, s in src.view[3]], active)


def observation(x, y):
    periods = np.array(PERIODS, np.int32)
    opts = np.asarray(sh.GATES, np.int32)
    f, g = sh.observations(x), sh.observations(y)
    n = len(x.days)
    t1, c1 = sh.dates(x.days, 0, "每月")
    t2, c2 = sh.dates(y.days, n, "每月")
    cuts = np.r_[c1, c2]
    past = np.stack([sh.measure(*v, x.prices[-1], 0, cuts, periods) for v in f], axis=2)
    recent = np.stack([sh.measure(*v, y.prices[-1], n, c2, periods) for v in g], axis=2)
    past[len(c1) :, ..., 8] = np.minimum(past[len(c1) :, ..., 8], recent[..., 8])
    recent[..., 8] = 0
    past[len(c1) :] += recent
    s1, s2 = f[1][1], g[1][1]
    s = np.column_stack(
        [np.where(s1 >= n, -1, s1), np.where(s2 >= 0, s2 + n, -1)]
    ).astype(np.int32)
    r = np.column_stack([f[1][-1], g[1][-1]])
    act = sh.last_results(s, r, opts)
    return past, act, (len(c1), len(c2))


def rank(points, stats, tags):
    cache = {}
    values = []
    for q in points.itertuples():
        if q.window not in cache:
            z = stats[:, PERIODS.index(q.window)]
            cache[q.window] = (sr.values(z), z[:, :, :, 1].min(axis=1))
        raw, n = cache[q.window]
        v = raw[:, sr.STYLES.index(q.style)]
        val = v.min(axis=1) if q.channel == "最弱" else v.mean(axis=1)
        values.append(np.where(n >= q.minimum, val, sr.INVALID))
    a = np.stack(values)
    m = fast.medians(a.reshape(-1, a.shape[-1]), tags).reshape(a.shape)
    share = points.shrink.to_numpy()[:, None, None]
    return np.round((1 - share) * a + share * m, 12)


@njit(cache=True)
def nomination(grades, typ, template, active):
    n, m, z = grades.shape
    ids = np.full((n, m, 4), -1, np.int16)
    pos = np.zeros((n, m, 2), np.int16)
    for j in range(n):
        for k in range(m):
            areas = np.full(18, -1e8)
            codes = np.full(18, -1, np.int32)
            for i in range(z):
                if active[j] and template[i] != 3 and template[i] != 6:
                    continue
                quality = grades[j, k, i]
                if quality <= -1e7:
                    continue
                pos[j, k, 0] += 1
                pos[j, k, 1] += int(quality > 0)
                group = typ[i]
                if quality > areas[group]:
                    areas[group] = quality
                    codes[group] = i
            for slot in range(4):
                best = -1
                for g in range(18):
                    if codes[g] < 0:
                        continue
                    if (
                        best < 0
                        or areas[g] > areas[best]
                        or (areas[g] == areas[best] and codes[g] < codes[best])
                    ):
                        best = g
                if best < 0:
                    break
                ids[j, k, slot] = codes[best]
                codes[best] = -1
    return ids, pos


def clocks(x, y):
    out = []
    for i, src in enumerate((x, y)):
        t, c = sh.dates(src.days, i * len(x.days), "每月")
        out.append(sr.clock(src.days, t, i == 1))
    return out


def setup(x, y, points=None, check=True):
    if points is None:
        points = st.coordinates(sa.ATTEND)
    require(
        points.window.isin(PERIODS).all()
        and np.array_equal(x.book.template, y.book.template),
        "窗口条件不一致",
    )
    stats, flags, lengths = observation(x, y)
    chosen = rank(points, stats, x.book.template.to_numpy())
    stencils = clocks(x, y)
    z = SimpleNamespace(
        grades=chosen,
        flags=flags,
        lengths=lengths,
        params=points,
        templates=x.book.template.to_numpy(),
        forms=pd.factorize(x.book.setup)[0].astype(np.int32),
        active=points.universe.eq("活跃").to_numpy(),
        watch=points.gate.to_numpy(),
        policy=points.policy.to_numpy(),
        source=stencils,
        cadence=(points.rank_id.to_numpy() % len(sr.CYCLES)),
        splits=[
            np.maximum(0, s.days.searchsorted([str(b) + "0101" for b in years]) - 1)
            for s, years in zip((x, y), sw.YEARS, strict=True)
        ],
    )
    if check:
        idx, sup = nomination(chosen, z.forms, z.templates, z.active)
        for k, (stage, src) in enumerate(zip(("past", "recent"), (x, y), strict=True)):
            supply = sw.load(stage, src)
            left = 0 if not k else lengths[0]
            n = left + lengths[k]
            col = 0 if not k else len(x.days)
            rows = points.rank_id.to_numpy() // len(sr.CYCLES)
            require(
                np.array_equal(supply[1][rows], idx[:, left:n])
                and np.array_equal(supply[2][rows], sup[:, left:n])
                and np.array_equal(supply[3], flags[:, :, col : col + len(src.days)]),
                "加速排名未复现",
            )
    return z


@njit(cache=True)
def run(
    ids,
    good,
    clock,
    gates,
    cadence,
    gate,
    policies,
    market,
    picks,
    sold,
    op,
    mark,
    starts,
):
    records = np.empty((len(ids), len(starts), 4))
    for i in range(len(ids)):
        menus, ready = sk.schedule(
            i * len(clock) + cadence[i], clock, ids, good, gates, picks, market, gate[i]
        )
        order, high = sk.deploy(menus, ready, market, policies[i])
        for k in range(len(starts)):
            records[i, k] = sk.metrics(order, high, picks, sold, op, mark, starts[k])
    return records


def apply(z, x, y, grade, flags, check=False):
    ids, good = nomination(grade, z.forms, z.templates, z.active)
    out = []
    for k, src in enumerate((x, y)):
        lo = 0 if k == 0 else z.lengths[0]
        hi = lo + z.lengths[k]
        h = 0 if k == 0 else len(x.days)
        gate = flags[:, :, h : h + len(src.days)]
        vals = run(
            ids[:, lo:hi],
            good[:, lo:hi],
            z.source[k],
            gate,
            z.cadence,
            z.watch,
            z.policy,
            np.ascontiguousarray(src.view[2]),
            *src.prices,
            z.splits[k],
        )
        if check:
            old = st.read(st.PAST if not k else st.RECENT)[z.params.serial.to_numpy()]
            require(np.allclose(vals, old, atol=1e-11, rtol=1e-11), "重放结果改变")
        out.append(vals)
    return np.concatenate(out, axis=1)


def revised(z, x, y, target):
    target = np.asarray(target)
    cols = np.flatnonzero(np.isin(z.templates, target))
    require(len(cols) == len(target) * 72, "变动的买点数量不符")
    obs, gates, _ = observation(changes(x, cols), changes(y, cols))
    rules = rank(z.params, obs, z.templates[cols])
    return cols, rules, gates


def perform(z, x, y, target, check=False):
    cols, changed, enabled = revised(z, x, y, target)
    scores = z.grades.copy()
    gate = z.flags.copy()
    scores[:, :, cols] = changed
    gate[:, cols] = enabled
    if check:
        require(
            np.array_equal(scores, z.grades) and np.array_equal(gate, z.flags),
            "观察局部重估变化",
        )
    return apply(z, x, y, scores, gate, check)
