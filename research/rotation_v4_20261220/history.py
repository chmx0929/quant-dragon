"""同一套新旧规则的连续、历史首日重启与每月冷启动。年中切片不清除原持仓与历史。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from research.exit_v4_20261220 import accounts
from research.multi_v4_20261220 import metrics

from . import batch, catalog, ledger
from . import engine as e
from . import rules as r
from .inputs import DIRECT, FIRST


def runs(g, tag, origin, mode, kind):
    return [
        dict(tag=tag, origin=origin, mode=mode, kind=kind, **a)
        for a in metrics.years(g)
    ]


def annual(data, old, plans):
    rows = []
    risk = []
    pieces = []
    for k, p in plans.items():
        # 未在 2023 年前定义的滚动选择，不能事后拿首段参数向过去回放。
        for start, end in [
            (20110101, 20170101),
            (20170101, 20230101),
            (20170101, 0),
            (20200101, 0),
            (FIRST, 0),
            (20240101, 0),
            (20250101, 0),
            (DIRECT, 0),
            (20260101, 0),
        ]:
            if start < FIRST and isinstance(p, dict):
                continue
            source = old if start == 20110101 else data
            for mode in (
                ("matched", "direct", "joint", "joint_late")
                if start >= FIRST
                else ("matched", "direct", "directFive_late")
            ):
                stats, day, _, _ = e.run(source, p, start, mode, end=end)
                g = ledger.record(day)
                why = "ended" if end else "fresh"
                rows += runs(g, k, start, mode, why)
                if start == FIRST and not end:
                    for date in (20240101, 20250101, DIRECT, 20260101):
                        i = g.index.searchsorted(date)
                        z = metrics.measure(
                            g.iloc[i:], g.nav.iloc[i - 1], g.index[i - 1]
                        )
                        pieces.append(
                            dict(
                                tag=k,
                                cut=date,
                                mode=mode,
                                opening_held=g.held.iloc[i - 1],
                                **z,
                            )
                        )
                    for v in accounts.risk(g, verify=True):
                        risk.append(dict(tag=k, mode=mode, **v))
    return dict(
        history=pd.DataFrame(rows), risk=pd.DataFrame(risk), carry=pd.DataFrame(pieces)
    )


def months(data, plans):
    """每个自然月第一个可用交易日空仓开始，复利仅 242 日，不要求最后一笔强平。"""
    panels = []
    t = data.days
    list(plans)
    for origin, end in ((20170101, 20230101), (FIRST, 0)):
        group = {k: p for k, p in plans.items() if not isinstance(p, dict)}
        dynamic = {
            k: p for k, p in plans.items() if isinstance(p, dict) and origin >= FIRST
        }
        ids = np.unique(t[data.lo(origin) :] // 100, return_index=True)[1] + data.lo(
            origin
        )
        stop = data.lo(end) if end else len(t)
        for i in ids[ids + 242 <= stop]:
            for mode in (
                ("matched", "joint_late")
                if origin == FIRST
                else ("matched", "directFive_late")
            ):
                a = int(t[i])
                b = int(t[i + 242]) if i + 242 < len(t) else 0
                z = batch.frame(data, group, start=a, mode=mode, end=b)
                if dynamic:
                    alt = pd.DataFrame(
                        {
                            k: e.run(data, p, a, mode, end=b)[0]
                            for k, p in dynamic.items()
                        }
                    ).T
                    z = pd.concat([z, alt])
                panels.append(
                    z.rename_axis("tag")
                    .reset_index()
                    .assign(origin=origin, start=a, last=t[i + 241], mode=mode)
                )
    all_ = pd.concat(panels, ignore_index=True)
    results = []
    comparisons = []
    for (mode, origin), section in all_.groupby(["mode", "origin"]):
        for tag, current in section.groupby("tag"):
            common = dict(tag=tag, mode=mode, origin=origin, windows=len(current))
            results.append(
                dict(
                    **common,
                    positive=(current.gain > 0).sum(),
                    minimum=current.gain.min(),
                    first=current.loc[current.gain.idxmin(), "start"],
                    worst=current.dd.max(),
                    maxdd_start=current.loc[current.dd.idxmax(), "start"],
                    median=current.gain.median(),
                    win=current.win.median(),
                    dd=current.dd.median(),
                    sharpe=current.sharpe.median(),
                    closed=current.n.sum(),
                )
            )
            for ref in (*r.OLD, "H0"):
                if ref == tag:
                    continue
                delta = (
                    current.set_index("start")[["gain", "dd", "win", "sharpe"]]
                    - section.loc[section.tag == ref].set_index("start")[
                        ["gain", "dd", "win", "sharpe"]
                    ]
                )
                assert len(delta) == len(current)
                comparisons.append(
                    dict(
                        **common,
                        against=ref,
                        gain=(delta.gain > 1e-10).sum(),
                        safer=(delta.dd < -1e-10).sum(),
                        win=(delta.win > 1e-10).sum(),
                        sharpe=(delta.sharpe > 1e-10).sum(),
                        ties=(delta.gain.abs() < 1e-10).sum(),
                        mid_gain=delta.gain.median(),
                        mid_sr=delta.sharpe.median(),
                    )
                )
    return dict(
        months=all_, windows=pd.DataFrame(results), pairs=pd.DataFrame(comparisons)
    )


def run(data, old):
    plans = catalog.from_archive(catalog.DEEP)
    return {**annual(data, old, plans), **months(data, plans)}
