"""保留净值、委托、实际身份和逐日入选依据。率为小数，报告另转百分数。"""

from __future__ import annotations

from math import sqrt

import numpy as np
import pandas as pd

from . import account, candidates
from .rules import GAPS
from .common import COST
from .stats import Result


def day(p, i):
    return str(p.days[int(i)]) if i >= 0 else ""


def expose(z, info, rule, left, right, cost=COST, book=None, **kwargs):
    p = z.p
    if book is None:
        book = candidates.book(z, info, rule)
    summary, nav, orders = account.trace_book(
        z, info, book, rule, left, right, sqrt(1 - cost), **kwargs
    )
    trace = pd.DataFrame(nav, columns=account.DAILY)
    trace.insert(0, "day", p.days[left:right])
    trace["breadth"] = z.breadth[left:right]
    trace["gate"] = z.gates[left:right, rule.market]
    trace["candidate_count_top32"] = (book[left:right, :, 0] >= 0).sum(axis=1)
    out = []
    for lot in orders:
        j, k, t, b, s, e, reason = map(int, lot[:7])
        trigger = t + 1 + kwargs.get("wait", 0)
        record = dict(
            signal=day(p, t),
            target=day(p, trigger),
            code=str(p.codes[j]),
            entry=day(p, b),
            exit_signal=day(p, s),
            exit=day(p, e),
            reason=account.REASONS[reason],
            spent=lot[7],
            units=lot[8] if b >= 0 else 0.0,
            value=lot[9] if b >= 0 else 0.0,
            slot=int(lot[10]) + 1,
            hold=e - b if e >= 0 else None,
            net=lot[9] / lot[7] - 1 if e >= 0 else None,
            status="missed" if b < 0 else "closed" if e >= 0 else "open",
            entry_raw=p.open[trigger, j],
            entry_ref=p.pre_close[trigger, j],
            entry_factor=p.factor[trigger, j],
            gap_bp=GAPS[rule.gap],
            exit_raw=p.open[e, j] if e >= 0 else None,
            exit_factor=p.factor[e, j] if e >= 0 else None,
            signal_close=p.close[t, j],
            signal_factor=p.factor[t, j],
            rank=int(np.flatnonzero(book[t, :, 0] == j)[0]) + 1,
            record=k,
            planned_occupancy=trace.positions.iat[t - left],
        )
        if k >= 0:
            item = info.r.iloc[k]
            wave = info.w.iloc[item.wave]
            if item.j != j or item.t > t or wave.confirm_idx != item.t:
                raise ValueError("核心身份日期或证券错位")
            record.update(
                confirmed=str(item.confirmed),
                age=t - int(item.t),
                wave=int(item.wave),
                group=item.group,
                label=item["name"],
                wave_start=item.start,
                kind=int(item["mode"]),
                mask=int(item["mask"]),
                roles=item.roles,
                correlation=item["corr"],
                move=wave["move"],
                wave_n=wave.n,
            )
        out.append(record)
    tx = pd.DataFrame(out)
    if tx.empty:
        tx = pd.DataFrame(
            columns="code signal entry exit_signal exit reason hold net spent units status value".split()
        )
    result = Result(trace, tx)
    stats = result.metrics("trace", cost=cost)
    if not (
        abs(summary["total"] - stats["total"] / 100) < 1e-10
        and abs(summary["dd"] - stats["dd"] / 100) < 1e-10
        and summary["closed"] == stats["closed"]
        and summary["wins"] == stats["wins"]
    ):
        raise RuntimeError("逐笔明细与内核计分不符")
    return result


def daily_names(z, info, rule, book, left, right):
    """仅记录信号日已知项目，不拼接次日开盘或未来收益。"""
    p = z.p
    rows = []
    for t in range(left, right):
        if not z.gates[t, rule.market] or (rule.day and rule.day != p.weekday[t]):
            continue
        for seq, (j, k) in enumerate(book[t], 1):
            if j < 0:
                break
            r = info.r.iloc[k]
            rows.append(
                (
                    str(p.days[t]),
                    seq,
                    str(p.codes[j]),
                    k,
                    r.wave,
                    r.group,
                    r["name"],
                    r.roles,
                    r.confirmed,
                    t - r.t,
                    p.close[t, j],
                    p.amount[t, j],
                    p.mark[t, j] / p.mark[t - 5, j] - 1,
                    p.mark[t, j] / p.mark[t - 249 : t + 1, j].max(),
                    z.breadth[t],
                )
            )
    return pd.DataFrame(
        rows,
        columns="date rank code record wave group name roles confirmed age raw_close amount ret5 high_fraction breadth".split(),
    )
