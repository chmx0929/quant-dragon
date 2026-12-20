"""截止日、年度切换、历史资金状态与事件边界。逐日缩短外部数组验证前缀不因未来改变。"""

from __future__ import annotations

from itertools import product

import numpy as np
import pandas as pd
from numba import njit, prange

from research.duo_v4_20261220 import portfolio as po
from research.multi_v4_20261220 import engine as base
from research.multi_v4_20261220 import metrics, tilts, timing
from research.multi_v4_20261220.universe import Tape

from . import audit, cases, legacy, simple
from . import design as d
from . import engine as e
from . import readouts as ro
from . import shocks as sh


@njit(cache=True)
def truncate(t, end):
    return Tape(
        t.day[:end],
        t.code[:end],
        t.leg[:end],
        t.calm[:end],
        t.weak[:end],
        t.skip[:end],
        t.budget[:, :, :end],
        t.corr[:, :end],
        t.bars[:end],
        t.depth[:end],
    )


@njit(cache=True, parallel=True)
def prefixes(t, lo, mode, tr, left, right, idx, w):
    mask = np.zeros((len(t.day), 4), np.int32)
    n = len(t.day) - lo
    x, y = e.linked(t, left, right, idx, lo, len(t.day), mode, 0, mask, mask, tr)
    g, _ = po.assemble(x, y, w[lo:], True)
    passed = np.zeros(n, np.bool_)
    for j in prange(n):
        end = lo + j + 1
        source = truncate(t, end)
        v = mask[:end]
        x1, y1 = e.linked(
            source, left, right, idx[:end], lo, end, mode, 0, v, v, tr[:end]
        )
        g1, _ = po.assemble(x1, y1, w[lo:end], True)
        passed[j] = (
            np.array_equal(x[: j + 1], x1)
            and np.array_equal(y[: j + 1], y1)
            and np.array_equal(g[: j + 1], g1)
        )
    return passed


@njit(cache=True, parallel=True)
def prior_prefix(t, lo, mode, a, b):
    mask = np.zeros((len(t.day), 4), np.int32)
    n = len(t.day) - lo
    ix = np.zeros(1, np.int32)
    x, y, _ = po.independent(t, a, ix, b, ix, lo, len(t.day), mode, mask, mask)
    passed = np.zeros(n, np.bool_)
    for j in prange(n):
        end = lo + j + 1
        source = truncate(t, end)
        v = mask[:end]
        u, w, _ = po.independent(source, a, ix, b, ix, lo, end, mode, v, v)
        passed[j] = np.array_equal(x[: j + 1], u) and np.array_equal(y[: j + 1], w)
    return passed


def clock_checks(env, tags):
    t = env.t
    lo = t.day.searchsorted(d.b.G)
    reports = []
    for tag, mode in product(tags, ("matched", "joint")):
        idx = d.scene(mode)[0]
        if tag in env.policy:
            a, b, path, w = d.clocks(t, env.policy[tag])
            ok = prefixes(t, lo, idx, env.tr, a, b, path, w)
            # 每条新规则当日按日历取用；前 N 日频次全部以明确切片独立重算。
            for i in range(lo, len(t.day)):
                p = audit.at(env.policy[tag], t.day[i])
                assert w[i] == audit.target(t, i, p)
                assert tuple(a[path[i]]) == p.left and tuple(b[path[i]]) == p.right
        else:
            a = np.array([env.q["S2" if tag == "Original" else tag]], float)
            b = np.array([env.q["K"]], float) if tag == "Original" else a
            ok = prior_prefix(env.a.tape, lo, idx, a, b)
        assert ok.all(), (tag, mode, t.day[lo:][~ok][:3])
        reports.append(
            dict(
                tag=tag,
                mode=mode,
                cuts=len(ok),
                rows=len(ok) * (len(ok) + 1) // 2,
                mismatch=int((~ok).sum()),
            )
        )
    return pd.DataFrame(reports)


def inputs(env):
    rows = []
    t = env.t
    for end in sorted(
        {
            int(t.day.searchsorted(k))
            for k in (20230101, d.b.G, 20240101, 20250101, 20260101)
        }
        | {int(i + 1) for i in np.flatnonzero((t.day >= d.b.G) & (t.code >= 0))}
    ):
        small = timing.short(t, end)
        np.testing.assert_array_equal(d.atr(small), env.tr[:end])
        for period in (2, 3, 4, 5, 8):
            np.testing.assert_array_equal(
                d.history(small, period), d.history(t, period)[:end]
            )
        # 重算仓位倾斜与 70 余项旧特征的日期切片。频次、波幅等新输入不得读买入日结果。
        if (
            end
            in {
                t.day.searchsorted(n)
                for n in (20230101, d.b.G, 20240101, 20250101, 20260101)
            }
            or len(rows) % 10 == 0
        ):
            z = tilts.factors(env.a, False, end)
            pd.testing.assert_frame_equal(z, env.f.iloc[:end], check_exact=True)
            count = len(z.columns)
        else:
            count = 0
        rows.append(dict(cut=t.day[end - 1], size=end, features=count, frequency=5))
    # 每条 40 日历史跳空与 60 次机会的排序，以该信号之前的有效样本为参考。
    history = []
    gap = []
    for i in np.flatnonzero(t.code >= 0):
        c = t.code[i]
        p = t.bars[i - 39 : i + 1, c, :5] if i >= 39 else None
        if p is None or np.min(p) <= 0:
            continue
        observation = min(p[:, 1] / p[:, 0] - 1.0)
        sample = history[-60:]
        expected = (
            sum(int(v < observation) - int(v > observation) for v in sample)
            / len(sample)
            if len(sample) >= 20
            else 0.0
        )
        actual = env.f.gapmin40.iloc[i]
        np.testing.assert_allclose(expected, actual, atol=1.0e-11)
        gap.append(dict(day=t.day[i], n=len(sample), value=observation, result=actual))
        history.append(observation)
    return dict(upstream=pd.DataFrame(rows), gaps=pd.DataFrame(gap))


def plan_checks(env, annual=None, policies=None):
    """暗中载入已有盈亏、在年初清仓或事后重发计划都会破坏此处的跨年断言。"""
    if annual is None:
        annual = ro.gather("annual")
    schedules = []
    changed = []
    for tag, p in (env.policy if policies is None else policies).items():
        if not isinstance(p, dict):
            continue
        t = env.t
        g, v, x, y = env.pair(tag)
        first = t.day.searchsorted(d.b.G)
        for date, pair in sorted(p.items()):
            idx = t.day.searchsorted(date)
            label = tag.split("_")
            if tag.startswith(("R_", "BR_", "SR_")):
                method = label[-1]
                bounds, maps = simple.bounds()
                window = next(w for w, due in maps[method].items() if due == date)
                start, stop = bounds[window]
            else:
                window = next(w for w, due in d.b.EFFECTIVE.items() if due == date)
                start, stop = d.b.WINDOWS[window]
            at = t.day.searchsorted(stop)
            assert at <= idx and t.day[at - 1] < date
            local = idx - first
            old_orders = int(x[local - 1, 6] + y[local - 1, 6]) if local else 0
            carried = int(g.held.iloc[local - 1]) if local else 0
            # 若只使用旧规则，到切换日晨间为止持仓与成交应完全相符。
            if local > 0:
                previous = {k: r for k, r in p.items() if k < date}
                _, _, l0, r0 = env.pair(previous, cut=t.day[idx + 1])
                for old_path, new_path in ((l0, x), (r0, y)):
                    np.testing.assert_array_equal(old_path[:-1], new_path[:local])
                    np.testing.assert_array_equal(
                        old_path[-1, [0, 1, 3, 5, 7, 10, 21, 23]],
                        new_path[local, [0, 1, 3, 5, 7, 10, 21, 23]],
                    )
            schedules.append(
                dict(
                    tag=tag,
                    effective=date,
                    first=t.day[t.day.searchsorted(start)],
                    last=t.day[at - 1],
                    applies=t.day[idx],
                    train=window,
                    window=stop,
                    carried=carried,
                    overnight=old_orders,
                    middle=pair.middle,
                    shift=pair.shift,
                    span=pair.span,
                    left=pair.left.life,
                    right=pair.right.life,
                )
            )
        prior = annual[
            (annual.tag == tag)
            & (annual.origin == d.b.G)
            & (annual["mode"] == "matched")
            & annual.year.eq(0)
        ].iloc[0]
        np.testing.assert_allclose(
            [v[k] for k in ("gain", "dd", "win", "sharpe")],
            [prior[k] for k in ("gain", "dd", "win", "sharpe")],
            atol=1.0e-9,
        )
        for year in metrics.years(g):
            if year["year"] > 0:
                changed.append(dict(tag=tag, **year))
    return dict(switches=pd.DataFrame(schedules), walk_year=pd.DataFrame(changed))


@njit(cache=True)
def restart(t, clock, left, right, index, weight, tr, lo, end, mode, style):
    """每次都从空仓、无历史成交开始。截止日仍有持仓只计市值，禁止把拟卖日收益归回。"""
    tiny = truncate(t, end)
    event = np.zeros((end, 4), np.int32)
    if style == 1:
        return legacy.original(tiny, left, right, lo, mode, event, event)
    if style == 2:
        y = base.walk(tiny, left, index, lo, end, mode, event, 0)[0]
        return (y[1], y[2], y[3], y[4], y[6], y[5], y[8])
    x, y = e.linked(
        tiny, left, right, index[:end], lo, end, mode, clock, event, event, tr[:end]
    )
    _, z = po.assemble(x, y, weight[lo:end], True, False)
    return z[0], z[1], z[2], z[3], z[6], z[5], z[7]


def cold(env, tags):
    day = env.t.day
    lo = day.searchsorted(d.b.G)
    starts = lo + np.unique(day[lo:] // 100, return_index=True)[1]
    history = []
    zero = np.zeros(1, np.int32)
    for tag in tags:
        if tag in env.policy:
            t = env.t
            a, b, idx, w = d.clocks(t, env.policy[tag])
            style = 0
        else:
            t = env.a.tape
            style = 1 if tag == "Original" else 2
            a = np.array([env.q["S2" if style == 1 else tag]], float)
            b = np.array([env.q["K"]], float) if style == 1 else a
            idx, w = zero, np.array([0.5])
        for i, mode in product(starts, ("matched", "direct", "joint", "late")):
            if i + 121 > len(day):
                continue
            for name, end in (
                ("to_end", len(day)),
                ("year", i + 242),
                ("half", i + 121),
            ):
                if end > len(day):
                    continue
                m, lag = d.scene(mode)
                row = dict(
                    zip(
                        sh.FIELDS,
                        restart(t, lag, a, b, idx, w, env.tr, i, end, m, style),
                        strict=True,
                    )
                )
                if not row["n"]:
                    row["win"] = np.nan
                if row["vol"] < 1.0e-11:
                    row["sharpe"] = np.nan
                if i == lo and name == "to_end":
                    z = metrics.measure(env.view(tag, day[i], mode))
                    np.testing.assert_allclose(
                        [row[k] for k in sh.FIELDS],
                        [z[k] for k in sh.FIELDS],
                        equal_nan=True,
                        atol=1.0e-9,
                        rtol=1.0e-10,
                    )
                history.append(
                    dict(
                        tag=tag,
                        mode=mode,
                        period=name,
                        first=day[i],
                        last=day[end - 1],
                        days=end - i,
                        **row,
                    )
                )
    out = pd.DataFrame(history)
    table = []
    for (mode, period), group in out.groupby(["mode", "period"]):
        split = {
            k: z.sort_values("first").set_index("first")
            for k, z in group.groupby("tag")
        }
        for tag, ref in product(tags, ("Four_H_Kpair", "Four_H_G50", "v4")):
            if tag == ref:
                continue
            z, m = split[tag], split[ref]
            assert z.index.equals(m.index)
            r = dict(
                tag=tag,
                mode=mode,
                period=period,
                ref=ref,
                starts=len(z),
                positive=(z.gain > 0).sum(),
            )
            for k in ("gain", "dd", "sharpe", "win"):
                diff = (z[k] - m[k]) * (-1 if k == "dd" else 1)
                r.update(
                    {
                        k + "_ok": (diff > 1.0e-10).sum(),
                        k + "_valid": diff.notna().sum(),
                        k + "_median": z[k].median(),
                        k + "_relative": diff.median(),
                    }
                )
            r["worst_gain"] = z.gain.min()
            r["worst_dd"] = z.dd.max()
            table.append(r)
    return {"restarts": out, "cold": pd.DataFrame(table)}


def run(env):
    ro.attach(env)
    tables = inputs(env)
    tables.update(plan_checks(env))
    tables["boundaries"] = cases.verify()
    print("输入与跨期边界通过", flush=True)
    tables["prefix"] = clock_checks(env, ro.ALL)
    print("截断日历", tables["prefix"].cuts.sum(), flush=True)
    tables.update(cold(env, ro.ALL))
    return tables, {"walk_year", "gaps", "restarts"}
