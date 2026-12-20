"""单线程路径和批量路径调用相同的事件结算。未记全日志时不会改变持仓决策。"""

from __future__ import annotations

import numpy as np
import pandas as pd
from numba import njit, prange

from . import engine as e
from . import rules as r
from .inputs import FIRST, Feed


@njit(cache=True, parallel=True)
def run(t, signals, sides, alloc, choices, lo, end, mode, lag, ev, paths):
    n = len(choices)
    out = np.empty((n, e.NSTAT))
    days = np.zeros((0, 0))
    empty = np.zeros((0, 0, 0))
    index = np.zeros(end, np.int32)
    for j in prange(n):
        job = choices[j]
        model = np.empty((1, 2, sides.shape[1]), np.int32)
        model[0, 0] = sides[job[0]]
        model[0, 1] = sides[job[1]]
        e.trade(
            Feed(t, signals[0], signals[1], signals[2], signals[3], signals[4]),
            model,
            alloc[job[2] : job[2] + 1],
            index,
            lo,
            end,
            mode,
            lag,
            ev,
            out[j],
            days,
            empty,
            empty,
            paths[j],
        )
    return out


@njit(cache=True, parallel=True)
def disturb(
    t, signals, models, weights, index, lo, end, mode, lag, base, actions, paths
):
    """在选定的信号或委托日制造独立扰动。每行若干次写入 (i, 字段, 值)。"""
    n = len(actions)
    out = np.empty((n, e.NSTAT))
    days = np.zeros((0, 0))
    empty = np.zeros((0, 0, 0))
    for j in prange(n):
        ev = base.copy()
        for k in range(actions.shape[1]):
            i, col, value = actions[j, k]
            if i >= 0:
                ev[i, col] = value
        e.trade(
            Feed(t, signals[0], signals[1], signals[2], signals[3], signals[4]),
            models,
            weights,
            index,
            lo,
            end,
            mode,
            lag,
            ev,
            out[j],
            days,
            empty,
            empty,
            paths[j],
        )
    return out


def encode(policies):
    choices = np.zeros((len(policies), 3), np.int32)
    side = {}
    money = {}
    for i, p in enumerate(policies):
        choices[i, 0] = side.setdefault(p.left, len(side))
        choices[i, 1] = side.setdefault(p.right, len(side))
        choices[i, 2] = money.setdefault(p.funds, len(money))
    return np.array(list(side), np.int32), np.array(list(money), np.int32), choices


def frame(data, plans, start=FIRST, mode="matched", event=None, end=None, save=False):
    stop = data.lo(end) if end else len(data.days)
    lo = data.lo(start)
    ev = e.faults(data.t) if event is None else event
    policies = plans.values() if isinstance(plans, dict) else plans
    args = encode(policies)
    records = np.empty((len(plans), stop - lo if save else 0))
    x = run(data.t, data.feed[1:], *args, lo, stop, *e.mode_arg(mode), ev, records)
    df = pd.DataFrame(
        x, columns=e.FIELDS, index=list(plans) if isinstance(plans, dict) else None
    )
    return (df, records) if save else df


def shocks(
    data, plan, actions, mode="matched", start=FIRST, base=None, end=None, save=False
):
    stop = data.lo(end) if end else len(data.days)
    lo = data.lo(start)
    left_book, r0, weights, index = r.book(data.t, plan)
    assert index[lo] >= 0
    ev = e.faults(data.t) if base is None else base
    x = np.ascontiguousarray(actions, dtype=np.int32).reshape(len(actions), -1, 3)
    records = np.empty((len(x), stop - lo if save else 0))
    out = disturb(
        data.t,
        data.feed[1:],
        np.stack([left_book, r0], axis=1),
        weights,
        index,
        lo,
        stop,
        *e.mode_arg(mode),
        ev,
        x,
        records,
    )
    df = pd.DataFrame(out, columns=e.FIELDS)
    return (df, records) if save else df
