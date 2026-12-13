"""独立 Python 账本、逐时点资格与交易前缀检查，不调用快速内核的买卖判据。"""

from __future__ import annotations

from collections import defaultdict
from math import isfinite, sqrt

import numpy as np
import pandas as pd

from .common import COST, OUT, POOLS, TRAIN, SCREEN, END
from .rules import AGE, GAPS, TIMEOUT


def tradable(p, t, j, buy, gap=950):
    """只用当日实际开盘、资格、停牌和限价，交叉相乘比较分价。"""
    px, ref = p.open[t, j], p.pre_close[t, j]
    lo, hi = p.floor[t, j], p.ceiling[t, j]
    if (
        p.halted[t, j]
        or not (0 < lo < hi and lo <= px <= hi)
        or not (p.factor[t, j] > 0 and isfinite(p.factor[t, j]))
        or (lo == 0.01 and hi in (99999.999, 999999.999))
    ):
        return False
    if buy:
        return (
            bool(p.valid[t, j])
            and px < hi
            and ref > 0
            and round(px * 100) * 10000 < round(ref * 100) * (10000 + gap)
        )
    return px > lo


def reason_today(p, info, t, j, item, rule):
    if not p.valid[t, j]:
        return "eligibility"
    entered = p.pos[item.entry]
    u = rule.exit
    px = p.close[t, j] * p.factor[t, j]
    start = p.open[entered, j] * p.factor[entered, j]
    if isfinite(px):
        if u in (8, 9, 26):
            length = {8: 5, 9: 10, 26: 20}[u]
            hist = slice(t - length + 1, t + 1)
            if px < (p.close[hist, j] * p.factor[hist, j]).mean() - 1e-10:
                return "MA"
        if u in (10, 11, 12, 24, 25):
            a, b = {10: (5, 4), 11: (8, 5), 12: (15, 8), 24: (3, 5), 25: (10, 7)}[u]
            if px / start >= 1 + a / 100 - 1e-10:
                return "target"
            if px / start <= 1 - b / 100 + 1e-10:
                return "stop"
        if u in (13, 14):
            peak = max(
                start,
                float(
                    np.nanmax(
                        p.close[entered : t + 1, j] * p.factor[entered : t + 1, j]
                    )
                ),
            )
            if px <= peak * ({13: 0.95, 14: 0.92}[u]) + 1e-10:
                return "trailing"
        if u == 22 and px > start and p.close[t, j] > p.open[t, j]:
            return "profit"
    if u in (15, 16, 17):
        w = info.w.iloc[item.wave]
        ids = np.asarray(w.members, dtype=int)
        first = w.confirm_idx

        def value(i):
            return np.sum(
                np.where(~p.delisted[i, ids], p.mark[i, ids] / p.mark[first, ids], 0.0)
            )

        if value(t) >= value(entered - 1) * {15: 1.05, 16: 1.10, 17: 1.15}[u] - 1e-10:
            return "group"
    if u == 23 and ((info.ri[:, 0] == t) & (info.ri[:, 1] == j)).any():
        return "renewal"
    if t - entered + 1 >= TIMEOUT[u]:
        return "timeout"
    return ""


def demand(condition, code):
    if not condition:
        raise ValueError(code)


def ledger(p, info, result, rule, ordered, cost=COST):
    """输入每日冻结的候选名单。独立恢复现金、持股和委托状态，不用未来卖日计算余额。"""
    bids = defaultdict(list)
    for item in result.orders.itertuples():
        bids[item.signal].append(item)
    held = {}
    pending = {}
    marks = {}
    covered = set()
    last = {}
    cash = nav = 1.0
    side = sqrt(1 - cost)
    error = 0.0
    tests = 0
    changes = writeoffs = delayed = missed = 0
    queued = []
    limit = GAPS[rule.gap]
    for row in result.nav.itertuples():
        d = row.day
        t = p.pos[d]
        day_sold = day_miss = day_buy = day_late = 0
        for j, item in list(held.items()):
            if p.delisted[t, j]:
                amount = 0.0
                writeoffs += 1
                demand(item.reason == "writeoff", f"退市未记损 {d}")
            elif j not in pending:
                continue
            elif not tradable(p, t, j, False):
                delayed += 1
                day_late += 1
                continue
            else:
                demand(
                    d > item.entry
                    and d > pending[j][0]
                    and pending[j][1] == item.reason,
                    f"提前兑现 {d}",
                )
                amount = (
                    item.spent
                    * (1 - cost)
                    * p.open[t, j]
                    / item.entry_raw
                    * p.factor[t, j]
                    / item.entry_factor
                )
            demand(
                item.exit == d and abs(amount - item.value) < 1e-9,
                f"退出错位或复权差异 {d}",
            )
            cash += amount
            del held[j]
            marks.pop(j)
            pending.pop(j, None)
            last[j] = t
            day_sold += 1
        for item in queued:
            j = p.col[item.code]
            demand(
                item.target == d and t - p.pos[item.signal] == 1 and j not in held,
                f"买入委托错位 {d}",
            )
            if not tradable(p, t, j, True, limit):
                demand(
                    item.status == "missed" and not item.entry, f"受阻买单被成交 {d}"
                )
                missed += 1
                day_miss += 1
                continue
            demand(
                item.entry == d
                and item.entry_raw == p.open[t, j]
                and item.entry_factor == p.factor[t, j],
                f"买入价格错误 {d}",
            )
            held[j] = item
            marks[j] = item.spent * side
            cash -= item.spent
            day_buy += 1
        for j, item in held.items():
            if np.isfinite(p.close[t, j]):
                marks[j] = (
                    item.spent
                    * side
                    * p.close[t, j]
                    / item.entry_raw
                    * p.factor[t, j]
                    / item.entry_factor
                )
                if (
                    p.factor[t, j] != item.entry_factor
                    and (item.entry, j) not in covered
                ):
                    changes += 1
                    covered.add((item.entry, j))
            if j not in pending:
                why = reason_today(p, info, t, j, item, rule)
                if why:
                    demand(item.exit_signal == d, f"卖出信号不符 {d} {j}")
                    pending[j] = (d, why)
        nav = cash + sum(marks.values())
        error = max(error, abs(nav - row.nav), abs(cash - row.cash))
        demand(
            error < 1e-8 and cash >= -1e-9 and len(held) <= rule.slots,
            f"净值或仓位异常 {d}",
        )
        demand(
            (len(held), len(pending), day_sold, day_buy, day_late, day_miss)
            == (
                row.positions,
                row.pending,
                row.sells,
                row.buys,
                row.delayed,
                row.missed,
            ),
            f"仓位计数差异 {d}",
        )
        queued = bids[d]
        available = rule.slots - len(held)
        desired = []
        if (
            d != result.nav.day.iat[-1]
            and available
            and cash > 1e-12
            and (not rule.day or p.weekday[t] == rule.day)
            and bool(row.gate)
        ):
            candidates = ordered[t]
            for j, k in candidates:
                if j < 0 or len(desired) == available:
                    break
                if j in held or t - last.get(j, -9999) < rule.cool:
                    continue
                desired.append((str(p.codes[j]), k))
        demand(
            [(v.code, v.record) for v in queued] == desired, f"昨日资金或排序错位 {d}"
        )
        demand(
            row.bids == len(queued)
            and len(queued) <= available
            and sum(v.spent for v in queued) <= cash + 1e-8,
            f"超额认购 {d}",
        )
        for item in queued:
            j = p.col[item.code]
            a, b = AGE[rule.age]
            demand(
                a <= item.age <= b
                and t - p.pos[item.confirmed] == item.age
                and np.all(p.suitable[t - item.age : t + 1, j]),
                f"使用过期或失效身份 {d} {item.code}",
            )
            demand(
                abs(item.spent - min(nav / rule.slots, cash / available)) < 1e-9,
                f"预算使用未来价格 {d}",
            )
            tests += 1
    demand(all(not v.exit for v in held.values()) and not queued, "期末状态不一致")
    return dict(
        nav_max_error=float(error),
        days=len(result.nav),
        orders=tests,
        held=len(held),
        ex_positions=changes,
        writeoffs=writeoffs,
        unfilled=missed,
        delayed=delayed,
    )


def prefix_pools():
    rows = []
    for source in POOLS:
        for field in ("waves", "roles"):
            full = pd.read_parquet(OUT / f"{field}_{source}_{END}.parquet")
            for end in (TRAIN, SCREEN):
                small = pd.read_parquet(OUT / f"{field}_{source}_{end}.parquet")
                pd.testing.assert_frame_equal(
                    full[full.confirmed <= end], small, check_exact=True
                )
                rows.append(dict(source=source, field=field, until=end, n=len(small)))
    return rows


def prefix(result, short):
    stop = short.nav.day.iat[-1]
    before = result.nav[result.nav.day <= stop].copy()
    # 末日不向样本外下单。价格、待卖、现金和持仓仍须完全一致。
    before.loc[before.day == stop, "bids"] = 0
    pd.testing.assert_frame_equal(before, short.nav, check_exact=True)
    terms = [
        "signal",
        "code",
        "target",
        "entry",
        "record",
        "slot",
        "spent",
        "entry_raw",
        "entry_factor",
    ]
    if len(short.orders):
        pd.testing.assert_frame_equal(
            result.orders[result.orders.signal < stop][terms],
            short.orders[terms],
            check_exact=True,
        )
    for key in ("exit_signal", "exit"):

        def selection(tx):
            return [
                (r.entry, r.code, getattr(r, key))
                for r in tx.itertuples()
                if getattr(r, key) and getattr(r, key) <= stop
            ]

        demand(selection(result.orders) == selection(short.orders), f"前缀 {key} 差异")
    return dict(end=stop, orders=len(short.orders), days=len(before), matched=True)
