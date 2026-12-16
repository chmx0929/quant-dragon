"""独立逐日现金账，复核加速账户、线上归档和关键参数。"""

import numpy as np
import pandas as pd

from engine.v7_execution import high_open_cutoff
from engine.v7_peer import Book
from engine.v7_rank import rank_key
from online.p01.roles_exit import judge_one, opening_allowed
from research.p01.roles import policy

from . import design, events, kernel
from .settings import COST, OUT, check, csv, require


def valid_open(p, t, j, cap=None):
    op, ref = p.open[t, j], p.pre_close[t, j]
    if not opening_allowed(
        "sell",
        op,
        ref,
        p.ceiling[t, j],
        p.floor[t, j],
        eligible=p.valid[t, j],
        halted=p.halted[t, j],
    ):
        # 跌停可以申买，等于下限本身不阻买。
        if cap is None or not (
            op == p.floor[t, j] and p.bounded[t, j] and not p.halted[t, j]
        ):
            return False
    if cap is None:
        return True
    return bool(
        p.valid[t, j]
        and np.isfinite(ref)
        and ref > 0
        and op < p.ceiling[t, j] - 1e-8
        and op < float(high_open_cutoff(ref, cap / 100))
    )


def direct_decisions(x):
    book = Book(x.a.p, x.a.base)
    result = np.full(x.a.stop, -1, np.int32)
    keys = {}
    bad = set()
    rows = []
    for i, r in enumerate(x.df.itertuples()):
        if not 5.5 < r.pct <= 9.5:
            continue
        lock = book.link(r.day, r.code)
        peer = book.measure(r.day, r.code, lock)
        if peer["weak"]:
            continue
        if not np.isfinite(r.tail):
            bad.add(r.t)
            continue
        key = (
            peer["strong"],
            *rank_key(
                "insec",
                sector_strength=r.strength,
                in_sec_pct=r.pct,
                gain_since_low=r.gain,
            ),
        )
        if r.t not in keys or key > keys[r.t]:
            result[r.t] = i
            keys[r.t] = key
        rows.append(
            dict(
                day=r.day,
                code=r.code,
                name=r.name,
                idx=i,
                group=r.k,
                strong=peer["strong"],
                pct=r.pct,
                strength=r.strength,
                gain=r.gain,
                online_pass=r.online,
                observed=getattr(r, "observed", None),
                main_kw=getattr(r, "main_kw", ""),
                core=getattr(r, "core", None),
                leader=getattr(r, "leader", None),
                intro_kw=getattr(r, "intro_kw", ""),
            )
        )
    for t in bad:
        result[t] = -2
    frame = pd.DataFrame(rows)
    if not frame.empty:
        frame["first"] = frame.idx.isin(result)
    return result, frame


def trace(
    x,
    buy=design.BUY0,
    sell=design.SELL0,
    *,
    cost=COST,
    start=None,
    until=None,
    direct=False,
    execution=None,
    exit_rule=None,
):
    a, p = x.a, x.a.p
    left, right = (
        a.begin if start is None else start,
        a.stop if until is None else until,
    )
    buy, sell = np.asarray(buy, float), np.asarray(sell, np.int32)
    plan = events.plan_one(buy, *x.buy_args)
    if direct:
        require(
            tuple(buy) == design.BUY0
            and tuple(sell) == design.SELL0
            and a.book == "base",
            "逐日核对参数不符",
        )
        require(np.array_equal(direct_decisions(x)[0], plan), "入选与独立排序不符")
        book = Book(p, a.base)
        scores = (
            pd.read_csv(OUT / "market_days.csv", dtype={"day": str})
            .set_index("day")
            .score.to_dict()
        )
    lag = policy.DELAY[int(buy[1])]
    confirmation = x.buy_args[5]
    side = np.sqrt(1 - cost)
    cash = nav = 1.0
    qty = 0.0
    j = -1
    held = bid = watch = None
    pending = False
    orders, history = [], []
    themes = pd.read_csv(OUT / "concepts.csv").name.tolist()
    used = False
    missing = 0
    for t in range(left, right):
        day = p.days[t]
        bought = sold = late = missed = 0
        if pending:
            op = p.open[t, j] if execution is None else execution[t, j]
            possible = (
                valid_open(p, t, j)
                and np.isfinite(op)
                and op > p.floor[t, j] + 1e-8
                and op <= p.ceiling[t, j] + 1e-8
            )
            if execution is not None and valid_open(p, t, j) and not np.isfinite(op):
                missing += 1
            if not possible:
                late = 1
            else:
                cash = qty * op * p.factor[t, j] * side
                orders[-1].update(
                    exit=day,
                    sale=op,
                    net=cash / orders[-1]["spent"] - 1,
                    status="已平仓",
                )
                held = None
                pending = False
                sold = 1
        if bid is not None:
            require(not sold and held is None, "同开盘换仓")
            i, cap = bid
            signal, j = x.signals[i]
            op = p.open[t, j] if execution is None else execution[t, j]
            if (
                execution is not None
                and valid_open(p, t, j, cap)
                and not np.isfinite(op)
            ):
                missing += 1
            if (
                valid_open(p, t, j, cap)
                and np.isfinite(op)
                and p.floor[t, j] - 1e-8 <= op < p.ceiling[t, j] - 1e-8
                and op < float(high_open_cutoff(p.pre_close[t, j], cap / 100))
            ):
                held = i
                bought = 1
                entry = t
                price = op * p.factor[t, j]
                qty = cash * side / price
                peak = cash = 0.0
                used = False
                orders[-1].update(entry=day, purchase=op, status="持仓中")
                if direct:
                    lock = book.link(p.days[signal], p.codes[j])
            else:
                missed = 1
                orders[-1].update(status="开盘放弃")
            bid = None
        nav = cash
        if held is not None:
            nav = qty * p.mark[t, j]
            if not pending:
                if direct:
                    hit = judge_one(
                        book,
                        scores,
                        day,
                        dict(code=p.codes[j], entry_date=p.days[entry]),
                        p.days[signal],
                        lock,
                    )
                    reason = {None: 0, "trail_give": 2, "max_hold": 3, "follow": 4}[
                        hit["rule"]
                    ]
                else:
                    u = t - signal
                    px = p.adj[t, j]
                    if np.isfinite(px):
                        peak = max(peak, px)
                    rule = events.trigger.py_func if exit_rule is None else exit_rule
                    reason, used = rule(
                        sell,
                        x.ordinary[held, u - 1],
                        peak,
                        px,
                        t - entry + 1,
                        px / price - 1,
                        a.protect[t],
                        x.flags[held, u],
                        p.close[t, j] < p.open[t, j],
                        used,
                    )
                if reason:
                    orders[-1].update(exit_signal=day, reason=reason, status="待卖")
                    pending = True
        if watch is not None and t == x.signals[watch, 0] + lag:
            cap = confirmation[watch, int(buy[1])]
            if cap >= 0:
                bid = (watch, int(cap if buy[6] else buy[5] * 100))
                orders[-1].update(status="待开盘")
            else:
                orders[-1].update(status="确认失败")
            watch = None
        if (
            held is None
            and watch is None
            and bid is None
            and t + 1 < right
            and plan[t] >= 0
        ):
            choice = plan[t]
            r = x.df.iloc[choice]
            orders.append(
                dict(
                    signal=day,
                    code=r.code,
                    name=r["name"],
                    spent=cash,
                    theme=r.sector
                    if x.mode in ("online", "overlay")
                    else themes[int(r.k)],
                    signal_pct=r.pct,
                    strong=bool(x.flags[choice, 0] & 16384),
                    wave=x.rel[choice, 0],
                    online_pass=bool(r.online),
                    status="待确认" if lag else "待开盘",
                )
            )
            if x.mode.startswith("joint"):
                orders[-1].update(
                    k=r.k,
                    age=r.age,
                    confirmed=p.days[t - int(r.age)],
                    other=r.other,
                    other_n=r.other_n,
                    cap_rank=r.cap_rank,
                    max_rank=r.max_rank,
                    main_kw=r.main_kw,
                    intro_kw=r.intro_kw,
                    evidence="主营"
                    if r.direct
                    else ("龙头及简介" if r.leading else "仅市值检验"),
                )
                if x.mode.startswith("joint_fin"):
                    require(
                        r.announced < day and r.qualified and r.link,
                        "信号日财报或同群不合格",
                    )
                    orders[-1].update(
                        evidence="财报主营" if r.direct else "概念内分项收入龙头",
                        main_kw=r.hit if r.direct else "",
                        intro_kw="",
                        item=r.bz_item,
                        item_type=r.bz_code,
                        period=r.period,
                        announced=r.announced,
                        disclosure=r.actual_date,
                        sales=r.bz_sales,
                        revenue=r.company_sales,
                        share=r.ratio,
                        sales_rank=r.sales_rank,
                        comparables=r.comparables,
                        sales_cut=r.sales_cut,
                        confirmed_peer_count=r.confirmed_peer_count,
                        confirmed_peer=r.confirmed_peer,
                    )
            if lag:
                watch = choice
            else:
                cap = confirmation[choice, int(buy[1])]
                require(cap >= 0, "当日确认不符")
                bid = (choice, int(cap if buy[6] else buy[5] * 100))
        history.append(
            dict(
                day=day,
                nav=nav,
                cash=cash,
                positions=int(held is not None),
                bids=int(bid is not None),
                pending=int(pending),
                buys=bought,
                sells=sold,
                missed=missed,
                delayed=late,
                watching=int(watch is not None),
                missing=missing,
            )
        )
    orders = pd.DataFrame(orders)
    for c in ("signal", "code", "entry", "exit_signal", "exit", "reason", "net"):
        if c not in orders:
            orders[c] = np.nan
    return pd.DataFrame(history), orders


def summary(h, o):
    nav = h.nav.to_numpy()
    trades = o.net.dropna()
    peak = np.maximum.accumulate(np.r_[1.0, nav])[1:]
    n = len(trades)
    wins = int((trades > 1e-12).sum())

    def shaved(k):
        return nav[-1] / np.prod(1 + trades.nlargest(k).clip(lower=0)) - 1

    return dict(
        equity=nav[-1],
        dd=float((1 - nav / peak).max()),
        n=n,
        w=wins,
        win=wins / n if n else np.nan,
        orders=len(o),
        exposure=h.positions.mean(),
        missed=h.missed.sum(),
        delayed=h.delayed.sum(),
        drop3=shaved(3),
        drop10=shaved(10),
        mean=trades.mean(),
        median=trades.median(),
        outstanding=h.positions.iloc[-1],
        tail_missing=h.missing.iloc[-1],
    )


def slices(h, o):
    day = h.day
    prev = h.nav.shift(1, fill_value=1.0)
    groups = {
        "full": np.ones(len(day), bool),
        "train": day <= "20241231",
        "later": day > "20241231",
        "through25": day <= "20251231",
        "last47": day >= "20260923",
    }
    groups.update(
        {str(year): day.str.startswith(str(year)) for year in range(2022, 2027)}
    )
    rows = []
    for key, mask in groups.items():
        if not mask.any():
            continue
        part = h.loc[mask].copy()
        part["nav"] /= prev.loc[mask].iloc[0]
        use = o[o.exit.isin(part.day)] if key != "full" else o
        stat = summary(part, use)
        stat["orders"] = int(o.signal.isin(part.day).sum())
        rows.append(dict(period=key, **stat))
    return pd.DataFrame(rows).set_index("period")


def verify_summary(frame, h, o):
    q = slices(h, o)
    data = [
        q.loc["full", "equity"],
        q.loc["full", "dd"],
        q.loc["train", "equity"],
        q.loc["through25", "equity"],
        q.loc["full", "n"],
        q.loc["full", "w"],
        q.loc["train", "n"],
        q.loc["train", "w"],
        q.loc["2025", "n"],
        q.loc["2025", "w"],
    ]
    require(
        np.allclose(frame, data, atol=1e-9, rtol=0),
        f"加速回放偏离逐日账户 {frame} {data}",
    )


def verify_online(x, h, o):
    ref = pd.read_csv(OUT / "reference_nav.csv", dtype={"day": str})
    for col in ref.columns:
        require(
            np.array_equal(h[col], ref[col])
            if col == "day"
            else np.allclose(h[col], ref[col], atol=1e-10, rtol=0),
            "逐日账本不符 " + col,
        )
    orders = pd.read_csv(
        OUT / "reference_orders.csv",
        dtype={k: str for k in ("signal", "entry", "exit_signal", "exit")},
    )
    for col in orders.columns:
        if col in ("spent", "net", "reason"):
            require(
                np.allclose(o[col], orders[col], equal_nan=True, atol=1e-10, rtol=0),
                "订单不符 " + col,
            )
        else:
            require(
                o[col].fillna("").tolist() == orders[col].fillna("").tolist(),
                "订单不符 " + col,
            )
    actual = direct_decisions(x)[1]
    ref = pd.read_csv(OUT / "reference_decisions.csv", dtype={"signal": str})
    require(
        set(zip(ref.signal, ref.code, ref.first_12))
        == set(zip(actual.day, actual.code, actual["first"])),
        "候选不符",
    )
    return float(np.max(np.abs(h.nav - pd.read_csv(OUT / "reference_nav.csv").nav)))


def fixed(a, modes=None, filename="fixed.csv"):
    from .relevance import VARIANTS
    from .themes import MODES

    result = []
    for mode in modes or ("online", *VARIANTS, *MODES, "overlay"):
        if not len(events.universe(a, mode)):
            continue
        x = events.tape(a, mode)
        h, o = trace(x, direct=True)
        error = verify_online(x, h, o) if mode == "online" else None
        if o.entry.notna().any():
            args, *_ = kernel.compress(x, *design.grid("fixed"))
            verify_summary(kernel.batch(*args)[0, 0], h, o)
        decisions, candidates = direct_decisions(x)
        stats = summary(h, o)
        result.append(
            dict(
                mode=mode,
                candidates=len(candidates),
                signal_days=(decisions >= 0).sum(),
                blocked_days=(decisions == -2).sum(),
                error=error,
                **stats,
            )
        )
        print(
            mode, len(candidates), stats["n"], stats["equity"], stats["dd"], flush=True
        )
        csv(mode + "_candidates.csv", candidates)
        csv(mode + "_nav.csv", h)
        csv(mode + "_orders.csv", o)
        csv(mode + "_periods.csv", slices(h, o).reset_index())
    csv(filename, pd.DataFrame(result))


if __name__ == "__main__":
    check()
    a = events.assets()
    events.with_book(a, "base")
    fixed(a)
