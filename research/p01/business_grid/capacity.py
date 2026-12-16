"""开盘容量压力路径。按信号限价预留现金，成交后核验可用量，部分卖出保留在途仓位。"""

from math import sqrt

import numpy as np
import pandas as pd
from config import fees
from engine.v7_execution import high_open_cutoff
from research.p01.roles import policy

from . import events, audit, auction_data, design
from .attribution import CORE
from .settings import OUT, COST, check, csv, require


def available(shares, t, j, day, part):
    if part is None:
        return np.inf
    fraction = 1 if day >= auction_data.FIRST_EXACT else 0.25
    return max(0, shares[t, j] * fraction * part)


def max_lot(cash, limit, code):
    # 限价已知、成交价格未知。取不突破预算的最大整手数，含最低佣金。
    shares = 100 * int(cash / (100 * limit))
    while shares > 0 and fees.buy_cash(shares * limit, code) > cash + 1e-8:
        shares -= 100
    return shares


def simulate(
    x,
    b,
    s,
    quotes,
    *,
    initial=1.0e6,
    part=None,
    begin=None,
    continuous=False,
    extra=0.0,
):
    a, p = x.a, x.a.p
    b, s = np.asarray(b, float), np.asarray(s, np.int32)
    first = a.begin if begin is None else begin
    plan = events.plan_one(b, *x.buy_args)
    lag = policy.DELAY[int(b[1])]
    rawcap = int(b[5] * 100)
    exits = events.exit_args(x)
    side = sqrt(1 - COST - extra)
    cash = initial
    value = initial
    history = []
    trades = []
    invested = 0.0
    watch = None
    pending = None
    live = False
    code = ""
    j = exit_signal = -1
    units = budget = debit = 0.0
    missed = partial = delayed = missing = attempts = 0
    for t in range(first, a.stop):
        day = p.days[t]
        sold = False
        if live and t > exit_signal:
            vol = available(quotes, t, j, day, part)
            if audit.valid_open(p, t, j) and vol > 0:
                raw_qty = units * p.factor[t, j]
                # 复权份额折算，最后的零股一次卖出。部分卖出仅取完整手数。
                filled = raw_qty if raw_qty <= vol + 1.0e-9 else 100 * int(vol / 100)
                if filled > 0:
                    amount = p.open[t, j] * filled
                    cash += (
                        amount * side
                        if continuous
                        else fees.sell_cash(amount, code) - amount * extra / 2
                    )
                    units -= filled / p.factor[t, j]
                    if units <= 1.0e-8:
                        live = False
                        sold = True
                        units = 0.0
                        trades[-1].update(
                            exit=day,
                            net=cash / budget - 1,
                            return_deployed=(cash - budget) / debit,
                        )
                if live:
                    delayed += 1
            else:
                delayed += 1
                missing += int(vol == 0)
        if pending is not None:
            i, cap = pending
            pending = None
            attempts += 1
            require(not live and not sold, "不可同开盘换仓")
            signal, j = x.signals[i]
            code = p.codes[j]
            if audit.valid_open(p, t, j, cap):
                top = float(high_open_cutoff(p.pre_close[t, j], cap / 100)) - 0.01
                require(top >= p.open[t, j] - 1e-8 and top > 0, "价格超限")
                requested = (
                    cash * side / top if continuous else max_lot(cash, top, code)
                )
                vol = available(quotes, t, j, day, part)
                missing += int(vol == 0)
                filled = requested if vol >= requested else 100 * int(vol / 100)
                if filled > 0:
                    budget = cash
                    partial += int(filled < requested - 1.0e-8)
                    amount = p.open[t, j] * filled
                    debit = (
                        amount / side
                        if continuous
                        else fees.buy_cash(amount, code) + amount * extra / 2
                    )
                    require(debit <= budget + 1.0e-7, "买入超过预算")
                    cash -= debit
                    units = filled / p.factor[t, j]
                    live = True
                    exit_signal = events.first_exit(s, i * 3 + lag, *exits)[0]
                    require(exit_signal >= t, "卖出信号越界")
                    trades.append(
                        dict(
                            signal=p.days[signal],
                            code=code,
                            entry=day,
                            budget=budget,
                            entry_limit=top,
                            requested=requested,
                            filled=filled,
                            deployed=debit,
                            investment=debit / budget,
                            net=np.nan,
                            exit=None,
                        )
                    )
                    invested += debit / budget
                else:
                    missed += 1
            else:
                missed += 1
        value = cash + units * p.mark[t, j] if live else cash
        require(value > 0 and np.isfinite(value) and cash >= -1.0e-6, "容量账户无效")
        if watch is not None and t == x.signals[watch, 0] + lag:
            cap = x.buy_args[5][watch, int(b[1])]
            if cap >= 0:
                pending = (watch, int(cap) if b[6] else rawcap)
            watch = None
        if (
            not live
            and pending is None
            and watch is None
            and t + 1 < a.stop
            and plan[t] >= 0
        ):
            i = plan[t]
            if lag:
                watch = i
            else:
                cap = x.buy_args[5][i, int(b[1])]
                require(cap >= 0, "当日信号未确认")
                pending = (i, int(cap) if b[6] else rawcap)
        history.append((day, value / initial, int(live)))
    h = pd.DataFrame(history, columns=["day", "nav", "holding"])
    o = pd.DataFrame(trades)
    if "net" not in o:
        o["net"] = np.nan
    wins = o.net.gt(1e-12).sum()
    n = o.net.count()
    z = h.nav.to_numpy()
    dd = (1 - z / np.maximum.accumulate(np.r_[1.0, z])[1:]).max()
    if not live:
        require(abs((1.0 + o.net).prod() - z[-1]) < 1.0e-7, "容量逐笔复利不符")
    return (
        dict(
            initial=initial,
            part=part,
            model="limit" if continuous else "lot",
            equity=z[-1],
            dd=dd,
            n=n,
            w=wins,
            win=wins / n if n else np.nan,
            missed=missed,
            partial=partial,
            delayed=delayed,
            missing=missing,
            attempts=attempts,
            open_end=live,
            invested=invested / max(1, len(o)),
            extra=extra,
        ),
        h,
        o,
    )


def panel(x, b, s, quotes, *, label, full=False):
    specs = []
    for extra in (0.0, 0.003):
        specs.append(("all", dict(continuous=True, extra=extra)))
    for phase in ("all", "exact"):
        for money in (1.0e5, 5.0e5, 1.0e6, 3.0e6) if full else (1.0e6,):
            for part in (None, 0.01, 0.05, 0.1):
                specs.append(
                    (
                        phase,
                        dict(
                            initial=money,
                            part=part,
                            begin=x.a.begin
                            if phase == "all"
                            else x.a.p.pos[auction_data.FIRST_EXACT],
                        ),
                    )
                )
    result = []
    for phase, kw in specs:
        stats, h, o = simulate(x, b, s, quotes, **kw)
        result.append(dict(label=label, mode=x.mode, phase=phase, **stats))
        if full and stats["part"] == 0.05 and stats["initial"] == 1.0e6:
            csv(f"capacity_{phase}_{x.mode}_nav.csv", h)
            csv(f"capacity_{phase}_{x.mode}_trades.csv", o)
        if full and stats["model"] == "limit" and x.mode == "online":
            ref = (
                pd.read_csv(
                    OUT.parent
                    / "role_lab_20261213/verified/interaction/conditioned/evidence/limit.csv"
                )
                .set_index("case")
                .loc["cond-peer-12-4-19-1"]
            )
            prefix = "stress" if kw["extra"] else "full"
            require(
                abs((stats["equity"] - 1) - ref[prefix + "_total"]) < 1.0e-9
                and abs(stats["dd"] - ref[prefix + "_dd"]) < 1.0e-9
                and stats["n"] == ref[prefix + "_closed"]
                and stats["w"] == ref[prefix + "_wins"],
                "线上限价预留核验不符",
            )
    return result


def check_fills(x, quotes):
    source = pd.read_csv(
        OUT / f"{x.mode}_orders.csv", dtype={"entry": str, "exit": str}
    )
    p = x.a.p
    rows = []
    for r in source.itertuples():
        for side, price in (("entry", "purchase"), ("exit", "sale")):
            day = getattr(r, side)
            if pd.isna(day):
                continue
            t, j = p.pos[day], p.col[r.code]
            px = getattr(r, price)
            require(abs(p.open[t, j] - px) < 1.0e-7, "成交对不上原开盘")
            v = quotes[t, j]
            rows.append(
                dict(
                    mode=x.mode,
                    day=day,
                    side=side,
                    code=r.code,
                    name=r.name,
                    price=px,
                    units=v,
                    source="match" if day >= auction_data.FIRST_EXACT else "proxy",
                    supported=v > 0,
                    notional=px * v,
                )
            )
    return rows


def main():
    check()
    a = events.assets()
    events.with_book(a, "base")
    quotes = np.load(auction_data.CACHE / "shares.npy", mmap_mode="r")
    outcomes = []
    fills = []
    for mode in CORE:
        x = events.tape(a, mode, stock=True)
        outcomes.extend(
            panel(x, design.BUY0, design.SELL0, quotes, label="fixed", full=True)
        )
        fills.extend(check_fills(x, quotes))
    d = pd.DataFrame(outcomes)
    csv("capacity.csv", d)
    f = pd.DataFrame(fills)
    csv("auction_fills.csv", f)
    print(
        f.groupby(["mode", "source"]).supported.agg(["size", "sum"]).to_string(),
        flush=True,
    )
    print(
        d[(d.part.eq(0.05) | d.part.isna()) & d.initial.eq(1.0e6) & d.extra.eq(0)]
        .round(5)
        .to_string(index=False),
        flush=True,
    )


if __name__ == "__main__":
    main()
