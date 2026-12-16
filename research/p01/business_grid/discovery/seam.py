"""独立的按日算账器。只看当日已执行的开平仓，不使用预先计算的卖出日期。"""

from dataclasses import dataclass
from decimal import Decimal, ROUND_CEILING
from types import SimpleNamespace

import numpy as np
import pandas as pd
from . import bank, blend_grid as bg, gross, rolling, reserve, prior_features as pf
from .common import init, table, dump, digest
from ..settings import require, OUT

RULES = {
    14: (0, 10, 5, 8),
    259: (500, 4, 0, 0),
    567: (150, 20, 12, 8),
}
KEYS = tuple(RULES)


@dataclass
class State:
    cash: float = 1.0
    units: float = 0.0
    order: dict | None = None


def allowed(p, t, j, gap=None):
    op = p.open[t, j]
    if (
        p.halted[t, j]
        or not p.bounded[t, j]
        or not (0 < p.floor[t, j] <= op <= p.ceiling[t, j] < 99999)
    ):
        return False
    if gap is None:
        return op > p.floor[t, j]
    if (
        not p.valid[t, j]
        or not p.seasoned[t, j]
        or not p.pre_close[t, j] > 0
        or op >= p.ceiling[t, j]
    ):
        return False
    cents = Decimal(str(p.pre_close[t, j])) * Decimal(10000 + int(gap)) / 100
    return Decimal(str(op)) * 100 < cents.to_integral_value(rounding=ROUND_CEILING)


def panels():
    # 开盘与止盈使用未经调整的实际开盘和已知复权因子。日内高低不触发成交。
    parts = []
    dates = []
    priorities = []
    sources = []
    for early in (True, False):
        phase = "proxy" if early else "lagged"
        a = bg.sources(phase)
        p = a.p
        with bg.active(phase):
            b = bank.restore("early_menu" if early else "menu", a)
            keys = np.array(KEYS)
            candidates = b.picks[keys].copy()
            series = b.dates
            j = candidates.clip(min=0)
            ticks = np.broadcast_to(np.arange(a.begin, a.stop), j.shape)
            source = b.tags.theme[ticks, j]
            concept = np.where(candidates >= 0, source, -1)
            require((concept[candidates >= 0] >= 0).all(), "买入概念缺失")
            require(
                not a.risk.all[
                    ticks[candidates >= 0], candidates[candidates >= 0]
                ].any(),
                "拟单风险遗漏",
            )
            quotes = np.load(
                (pf.STORE if early else OUT) / "concept_close.npy", mmap_mode="r"
            )
            prior, grade = rolling.layout(b, early)
            priorities.append(prior[1][0].copy())
            sources.append(grade)
            phase0 = SimpleNamespace(
                p=p,
                a=a,
                dates=series,
                proposals=candidates,
                k=concept,
                raw=quotes,
                begin=len(dates),
                end=len(dates) + len(series),
            )
            del b
        dates.extend(series)
        parts.append(phase0)
    seam = parts[1].begin
    require(len(dates) == len(set(dates)) and dates == sorted(dates), "跨期日历重叠")
    require(parts[1].p.days[parts[1].a.begin - 1] == dates[seam - 1], "面板间断")
    require(
        not (parts[0].proposals[:, -1] >= 0).any(),
        "跨年有新拟单，必须重新核实买入日风险",
    )
    priorities[0][-1] = priorities[1][0]
    return SimpleNamespace(
        parts=parts,
        seam=seam,
        dates=np.asarray(dates),
        order=np.concatenate(priorities),
        grade=pd.concat(sources, ignore_index=True),
    )


def tick(history, i):
    q = history.parts[int(i >= history.seam)]
    d = i - q.begin
    return q, d, q.a.begin + d


def close_reason(q, d, j, u, i):
    k = u["k"]
    rule = u["rule"]
    days = i - u["enter_i"] + 1
    _, duration, tp, sl = RULES[rule]
    price = q.p.close[d, j] * q.p.factor[d, j]
    if rule == 259:
        series = q.raw[d - 10 : d + 1, k]
        if (
            series[-1] < np.mean(series[:10])
            and 100 * (series[-1] / series[-4] - 1) < -1
        ):
            return "概念退潮"
    if np.isfinite(price):
        ret = (price / u["cost"] - 1) * 100
        if tp and ret >= tp - 1e-10:
            return "止盈"
        if sl and ret <= -sl + 1e-10:
            return "止损"
    if days >= duration:
        return "到期"
    return ""


def receive(history, q, day, d, i, slot):
    u = slot.order
    if u is None:
        return 0, 0
    p = q.p
    j = p.col[u["code"]]
    require(not p.delisted[d, j], "独立复核需处理退市")
    gap = RULES[u["rule"]][0]
    if not u["entry"]:
        require(i == u["signal_i"] + 1, "隔夜拟单跨日错位")
        if not allowed(p, d, j, gap):
            slot.order = None
            return 0, 0
        require(not q.a.risk.morning[d, j], "风险股误买")
        price = p.open[d, j] * p.factor[d, j]
        u.update(entry=day, enter_i=i, cost=price)
        slot.units = slot.cash / price
        slot.cash = 0.0
    if u["exit_signal"]:
        if allowed(p, d, j):
            require(i > u["enter_i"], "重复卖出或 T+0")
            price = p.open[d, j] * p.factor[d, j]
            value = price / u["cost"] - 1
            slot.cash = slot.units * price
            slot.units = 0.0
            u.update(exit=day, sold_i=i, net=0 if abs(value) < 1e-12 else value)
            slot.order = None
            return 1, int(u["net"] > 0)
    else:
        reason = close_reason(q, d, j, u, i)
        if reason:
            u.update(reason=reason, exit_signal=day)
    return 0, 0


def simulate(history, start, end, route, dual=False):
    slots = [State(), State()] if dual else [State()]
    deals = []
    nav = np.ones(end - start)
    n = np.zeros(end - start, int)
    w = n.copy()
    for i in range(start, end):
        q, x, d = tick(history, i)
        day = history.dates[i]
        p = q.p
        equity = 0.0
        blocked = set()
        m = i - start
        for s in slots:
            if i == history.seam and s.order is not None:
                past = history.parts[0]
                code = s.order["code"]
                before = past.p.mark[past.a.stop - 1, past.p.col[code]]
                after = p.mark[d - 1, p.col[code]]
                require(
                    np.isclose(before, after, atol=1e-9, rtol=1e-10),
                    "跨年复权基准不一致 " + code,
                )
            c, h = receive(history, q, day, d, i, s)
            n[m] += c
            w[m] += h
            equity += s.cash
            if s.order is not None:
                code = s.order["code"]
                blocked.add(code)
                equity += s.units * p.mark[d, p.col[code]]
        nav[m] = equity / len(slots)
        if not dual and slots[0].order is not None:
            continue
        for rule in route[i]:
            if rule < 0:
                continue
            seat = 1 if dual and rule == 567 else 0
            state = slots[seat]
            k0 = KEYS.index(rule)
            j = q.proposals[k0, x]
            if j < 0 or state.order is not None or p.codes[j] in blocked:
                continue
            code = p.codes[j]
            blocked.add(code)
            u = dict(
                rule=int(rule),
                slot=seat,
                signal=day,
                signal_i=i,
                entry="",
                exit="",
                exit_signal="",
                net=np.nan,
                code=code,
                k=int(q.k[k0, x]),
            )
            deals.append(u)
            state.order = u
            if not dual:
                break
    require(np.isfinite(nav).all() and (nav > 0).all(), "独立计算账户错误")
    return nav, n.cumsum(), w.cumsum(), pd.DataFrame(deals)


def constant(history, *labels):
    x = np.full_like(history.order, -1)
    x[:, : len(labels)] = labels
    return x


def shadow(history, start, end):
    obs = []
    config = []
    tickets = []
    for rule in KEYS:
        route = constant(history, rule)
        nav, c, h, orders = simulate(history, start, end, route)
        sold = orders[orders.exit.ne("")] if len(orders) else pd.DataFrame()
        if len(sold):
            src = sold[["sold_i", "slot", "net"]].to_numpy(float)
            src[:, 0] -= start
            src[:, 2] += 1
        else:
            src = np.empty((0, 3))
        require(len(src) == c[-1] and (src[:, 2] > 1).sum() == h[-1], "交易输赢不符")
        active = []
        for meta, mask in reserve.switches(nav, src):
            active.append(mask)
            if rule == 14:
                config.append(meta)
        obs.append(np.stack(active))
        tickets.append(orders)
    raw = np.stack(obs, axis=1)
    return raw, config, pd.concat(tickets, ignore_index=True)


def older(history, start, end):
    seg = "past" if not start else "recent"
    folder = gross.DIR / "rolling"
    daily = pd.read_parquet(folder / (seg + "_daily.parquet"))
    trades = pd.read_parquet(folder / (seg + "_trades.parquet"))
    checks = []
    for name, route in zip(
        rolling.GROUPS[:5],
        [
            history.order,
            constant(history, 14, 567),
            *[constant(history, k) for k in KEYS],
        ],
        strict=True,
    ):
        v, c, h, o = simulate(history, start, end, route, name == "固定双仓")
        before = 2017 if not start else 2022
        q = trades[(trades.algo == name) & trades.begin.eq(before)]
        visible = daily[(daily.algo == name) & daily.begin.eq(before)]
        require(
            np.allclose(visible.nav, v, atol=1e-10, rtol=1e-10)
            and np.array_equal(visible.n, c)
            and np.array_equal(visible.w, h),
            "无法独立复现逐日净值 " + name,
        )
        keys = ["signal", "code", "entry", "exit_signal", "exit", "slot"]

        def sort(r):
            return r[keys].sort_values(keys).reset_index(drop=True).astype(str)

        require(sort(q).equals(sort(o)), "独立开平仓不符 " + name)
        checks.append(
            dict(
                algo=name,
                start=before,
                n=int(c[-1]),
                w=int(h[-1]),
                days=len(v),
                orders=len(q),
                error=np.abs(visible.nav - v).max(),
            )
        )
    return checks


def windows(history):
    dates = history.dates
    n = len(dates)

    for year in range(2017, 2023):
        start = int(np.searchsorted(dates, str(year) + "0101"))
        x, spec, tx = shadow(history, start, n)
        if year == 2022:
            with np.load(gross.DIR / "reserve/recent_rules.npz") as f:
                require(
                    np.array_equal(f["active"][:, 2:], x), "独立模拟开关与原首年不符"
                )
        blank = np.ones((len(x), len(KEYS), n), bool)
        blank[:, :, start:] = x
        yield str(year), blank, spec, tx
    for year in range(2022, 2027):
        left = int(np.searchsorted(dates, str(year) + "0101"))
        right = int(np.searchsorted(dates, str(year + 1) + "0101"))
        # 观察账户在年初首日空仓，旧状态仅在上年的最后一个信号日之前有效。
        x, spec, _ = shadow(history, left, right)
        blank[:, :, left:right] = x

    yield "每年重启", blank, spec, None


def flag(meta):
    if meta["method"] == "无":
        return "原规则"
    if meta["method"] == "胜率不足":
        return f"胜率{meta['span']}"
    if meta["method"] == "回撤" and meta["span"] == 240 and meta["reopen"] in (50, 100):
        return f"回撤{meta['limit']}_{meta['reopen']}"
    return ""


def gate(history, past, delay, dual):
    ids = constant(history, 14, 567) if dual else history.order
    result = ids.copy()
    for pos, rule in enumerate(KEYS):
        block = np.zeros_like(result, bool)
        block[delay:] = ~past[pos, :-delay, None]
        result[block & (ids == rule)] = -1
    return result


def evaluate(history):
    out = gross.DIR / "seam"
    orders = []
    daily = []
    shadowlog = []
    curves = []
    plans = []
    checks = []
    n = len(history.dates)
    for seed, full, spec, tx in windows(history):
        if tx is not None:
            shadowlog.append(tx.assign(seed=seed))
        for i, meta in enumerate(spec):
            name = flag(meta)
            if not name:
                continue
            if seed != "2022" and name == "原规则":
                continue
            for wait in (1, 2):
                if wait == 2 and name == "原规则":
                    continue
                active = full[i]
                for dual in (False, True):
                    strat = "双仓" if dual else "年度三买点"
                    info = dict(strategy=strat, seed=seed, delay=wait, gate=name)
                    route = gate(history, active, wait, dual)
                    if seed == "每年重启":
                        initial = constant(history, 14, 567) if dual else history.order
                        for year in range(2023, 2027):
                            left = (
                                int(np.searchsorted(history.dates, str(year) + "0101"))
                                - 1
                            )
                            route[left : left + wait] = initial[left : left + wait]
                    for y in (2022, 2025, 2026):
                        begin = max(
                            history.seam,
                            int(np.searchsorted(history.dates, str(y) + "0101")) - 1,
                        )
                        v, c, h, trades = simulate(history, begin, n, route, dual)
                        stat = rolling.stats(v, c, h, 0, len(v))
                        row = dict(**info, begin=y)
                        curves.append(
                            dict(
                                **row, n=stat[0], w=stat[1], equity=stat[2], dd=stat[3]
                            )
                        )
                        if (
                            name not in ("原规则", "胜率8", "回撤15_50", "回撤20_50")
                            or wait != 1
                        ):
                            continue
                        # 一套参数在不同起点各自保留完整轨迹。
                        orders.append(trades.assign(**row))
                        daily.append(
                            pd.DataFrame(
                                dict(day=history.dates[begin:], nav=v, n=c, w=h, **row)
                            )
                        )
                        if y == 2022:
                            for m, key in enumerate(KEYS):
                                for t in (
                                    np.flatnonzero(np.diff(active[m].astype(int)) != 0)
                                    + 1
                                ):
                                    signal = int(t + wait)
                                    if history.seam <= signal < n:
                                        plans.append(
                                            dict(
                                                **info,
                                                expert=key,
                                                observation=history.dates[t],
                                                signal=history.dates[signal],
                                                enabled=bool(active[m, t]),
                                            )
                                        )
                        if seed == "2017" and y == 2022 and not dual:
                            for end in [history.seam + 100, history.seam + 710, n - 17]:
                                a, b, d, _ = simulate(
                                    history, begin, end, route[:end], dual
                                )
                                require(
                                    np.array_equal(a, v[: len(a)])
                                    and np.array_equal(b, c[: len(a)])
                                    and np.array_equal(d, h[: len(a)]),
                                    "交易时间倒流",
                                )
                                checks.append(
                                    dict(
                                        **row, cut=history.dates[end - 1], length=len(a)
                                    )
                                )
        print("seam", seed, len(curves), flush=True)
    q = rolling.metrics(pd.DataFrame(curves))
    table(out / "summary.csv", q)
    table(out / "shadow.parquet", pd.concat(shadowlog, ignore_index=True))
    table(out / "orders.parquet", pd.concat(orders, ignore_index=True))
    table(out / "daily.parquet", pd.concat(daily, ignore_index=True))
    table(out / "changes.csv", pd.DataFrame(plans))
    table(out / "prefix.csv", pd.DataFrame(checks))


def main():
    init()
    hist = panels()
    folder = gross.DIR / "seam"
    table(
        folder / "overlap.csv",
        pd.DataFrame(
            older(hist, 0, hist.seam) + older(hist, hist.seam, len(hist.dates))
        ),
    )
    table(folder / "ranking.csv", hist.grade)
    evaluate(hist)
    dump(
        folder / "proof.json",
        dict(
            days=len(hist.dates),
            files={
                t.name: digest(t) for t in folder.iterdir() if t.name != "proof.json"
            },
        ),
    )


if __name__ == "__main__":
    main()
