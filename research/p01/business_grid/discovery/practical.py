"""整手和现金账户压力复核，按证券费率、除权、竞价成交和在途卖单逐日记账。"""

from types import SimpleNamespace
from decimal import Decimal, ROUND_CEILING
from dataclasses import dataclass
import argparse
import numpy as np
import pandas as pd
from config import fees
from .. import auction_data
from ..settings import require
from . import panel, manual, metrics, dividend, reference, recipes
from .common import table, init, ROOT

FIRST = auction_data.FIRST_EXACT
DIR = ROOT / "practical"


@dataclass(frozen=True)
class Case:
    name: str
    money: int = 1_000_000
    part: float | None = None
    start: str = "20220104"
    slip: float = 0.0015
    allocation: float = 1.0
    first_bar: int = 1
    last_bar: int = 0
    response: str = ""


CASES = (
    Case("lot10", 100000),
    Case("lot100"),
    Case("lot500", 5000000),
    Case("slip2", slip=0.003),
    Case("slip5", slip=0.005),
    Case("cap10", part=0.1),
    Case("cap5", part=0.05),
    Case("cap1", part=0.01),
    Case("exact_unlimited", start=FIRST),
    Case("exact10", part=0.1, start=FIRST),
    Case("exact5", part=0.05, start=FIRST),
    Case("exact1", part=0.01, start=FIRST),
    Case("exact_small", 100000, 0.05, FIRST),
    Case("exact_large", 5000000, 0.05, FIRST),
    Case("half", allocation=0.5),
    Case("exact_half", part=0.05, start=FIRST, allocation=0.5),
)


def stock_tax(bought, sold):
    # 自买入之日起算，卖出前一日止，以自然月/年为单位。
    b = pd.Timestamp(bought)
    d = pd.Timestamp(sold)
    if d <= b + pd.DateOffset(months=1):
        return 0.20
    if d <= b + pd.DateOffset(years=1):
        return 0.10
    return 0.0


def charge(price, qty, day, code, sell, slip):
    if not qty:
        return 0.0
    gross = qty * price
    # 单笔最多 100 万股，卖出剩余零股并入末笔。
    full, remain = divmod(qty, 1_000_000)
    commission = full * fees.commission(price * 1_000_000)
    if remain:
        commission += fees.commission(price * remain)
    transfer = fees.transfer_fee(gross, code) * (2 if day < "20220429" else 1)
    stamp = (0.001 if day < "20230828" else 0.0005) * gross if sell else 0.0
    return commission + transfer + stamp + slip * gross


def ceiling(pre, upper, gap):
    cut = Decimal(str(pre)) * (Decimal(10000) + int(gap)) / Decimal(10000)
    hi = cut.quantize(Decimal(".01"), rounding=ROUND_CEILING) - Decimal(".01")
    return float(min(Decimal(str(upper)), hi))


def request(balance, px, day, code, slip):
    if balance <= 0 or px <= 0:
        return 0
    q = 100 * int(balance / (100 * px * (1 + slip + fees.COMMISSION_RATE)))
    while q and q * px + charge(px, q, day, code, False, slip) > balance + 1.0e-8:
        q -= 100
    return q


def limit(qty, book, t, j, day, part):
    if part is None:
        return qty
    volume = book[t, j]
    if not np.isfinite(volume) or volume <= 0:
        return 0
    allowed = volume * part * (1 if day >= FIRST else 0.25)
    return qty if qty <= allowed + 1.0e-8 else 100 * int(allowed / 100)


def calendar():
    data = pd.read_parquet(dividend.DIR / "ledger.parquet")
    items = {(int(x.t), int(x.j)): x for x in data.itertuples()}
    volume = np.load(auction_data.CACHE / "shares.npy", mmap_mode="r")
    return SimpleNamespace(div=items, volume=volume)


def replay(ac, rule, case, book):
    p = ac.a.p
    first = p.pos[case.start]
    # 从前一晚的收盘开始，第一天即可参与开盘。
    cash = float(case.money)
    history = []
    records = []
    receipts = []
    pending = held = None
    due = 0.0
    lock = None
    for t in range(max(ac.a.begin, first - 1), ac.a.stop):
        day = p.days[t]
        sold = bought = delayed = missed = partial = unknown = 0
        filled_cash = fee = tax = income = 0.0
        if held is not None:
            j = held.j
            if lock and day >= lock[0]:
                held.shares += lock[1]
                lock = None
            if p.delisted[t, j] and not held.swapped:
                event = ac.events.get(j)
                if event and event[1] >= 0 and t >= event[0]:
                    _, k, _ = event
                    from .actions import SWAPS

                    q = SWAPS[p.codes[j]][2]
                    held.shares = int(np.floor(held.shares * q + 1.0e-9))
                    held.trade_j = k
                    held.swapped = True
                    held.record.update(corporate="换股", converted=p.codes[k])
            k = held.trade_j
            if t >= first and k == held.j and not p.delisted[t, k]:
                action = book.div.get((t, k))
                if action is not None and action.record_date >= held.record["entry"]:
                    amt = held.shares * action.cash
                    shares = int(np.floor(held.shares * action.stock + 1.0e-8))
                    held.taxable += held.shares * (action.cash + action.bonus)
                    held.record["gross_div"] += amt
                    held.record["stock_div"] += shares
                    due += amt
                    pay = action.pay_date if pd.notna(action.pay_date) else day
                    if amt > 0:
                        receipts.append((pay, amt))
                    if shares:
                        on = (
                            action.div_listdate
                            if pd.notna(action.div_listdate)
                            else day
                        )
                        if on <= day:
                            held.shares += shares
                        else:
                            require(lock is None, "多次送股未上市")
                            lock = (on, shares)
                elif (
                    np.isfinite(p.factor[t - 1, k])
                    and abs(p.factor[t, k] - p.factor[t - 1, k]) > 1.0e-8
                ):
                    unknown = 1
                    held.record["unmapped"] += 1
            event = ac.events.get(j)
            forced = p.delisted[t, j] and (not event or event[1] < 0)
            if held.pending or forced:
                qty = held.shares
                px = p.open[t, k]
                slice_fee = None
                if forced:
                    from .actions import CASH

                    px = CASH.get(p.codes[j], (0.0,))[0]
                    held.record["corporate"] = "行权" if px else "无法变现"
                    take = qty
                elif qty and case.last_bar:
                    take, px, slice_fee = book.slice(p, t, k, case, qty, True, 0.0, 0.0)
                elif qty and manual.accepted(p, t, k, False):
                    take = limit(qty, book.volume, t, k, day, case.part)
                else:
                    take = 0
                if take:
                    require(t > held.bought and take <= qty, "卖出时间或数量错误")
                    portion = take / (qty + (lock[1] if lock else 0))
                    taxable = held.taxable * portion
                    held.taxable -= taxable
                    tax = taxable * stock_tax(held.record["entry"], day)
                    fee = (
                        charge(px, take, day, p.codes[k], True, case.slip)
                        if px
                        else 0.0
                    )
                    if slice_fee is not None:
                        fee = slice_fee
                    filled_cash = px * take
                    cash += filled_cash - fee - tax
                    held.shares -= take
                    held.record["sold_qty"] += take
                    held.record["div_tax"] += tax
                    held.record["cost"] += fee
                    held.record["sells"] += 1
                if held.shares == 0 and lock is None:
                    held.record.update(exit=day, net=(cash + due) / held.start - 1)
                    held = None
                    sold = 1
                else:
                    delayed = 1
        if pending is not None:
            require(not sold and held is None and not lock, "卖出开盘同时换仓")
            bid = pending
            pending = None
            j = bid.j
            code = p.codes[j]
            gap = recipes.GAPS[bid.rule.cap]
            if manual.accepted(p, t, j, True, gap):
                cap = ceiling(p.pre_close[t, j], p.ceiling[t, j], gap)
                require(p.open[t, j] <= cap + 1.0e-8, "开盘突破委托价")
                size = request(cash * case.allocation, cap, day, code, case.slip)
                if case.last_bar:
                    filled, px, fee = book.slice(
                        p, t, j, case, size, False, cap, cash * case.allocation
                    )
                else:
                    filled = limit(size, book.volume, t, j, day, case.part)
                    px = p.open[t, j]
                    fee = charge(px, filled, day, code, False, case.slip)
                if filled:
                    bought = 1
                    partial = int(size > filled)
                    expense = px * filled + fee
                    require(
                        filled % 100 == 0 and expense <= cash + 1.0e-8,
                        "不满足整手或资金不足",
                    )
                    held = bid
                    held.bought = t
                    held.shares = filled
                    held.trade_j = j
                    held.swapped = False
                    held.start = cash + due
                    held.peak = held.taxable = 0.0
                    held.pending = False
                    r = held.exit = ac.sells[held.rule.sell]
                    held.loss = (
                        min(18.0, max(2.0, ac.atr(t - 1, j) * r.atr10 / 10.0))
                        if r.atr10
                        else r.stop
                    )
                    held.record = dict(
                        code=code,
                        signal=p.days[t - 1],
                        entry=day,
                        buy=px,
                        cap=cap,
                        requested=size,
                        filled=filled,
                        deployed=expense / (cash + due),
                        spent=(cash + due) / case.money,
                        cost=fee,
                        gross_div=0.0,
                        div_tax=0.0,
                        stock_div=0,
                        unmapped=0,
                        sells=0,
                        sold_qty=0,
                        corporate="",
                        exit="",
                        net=np.nan,
                    )
                    records.append(held.record)
                    cash -= expense
                    filled_cash = px * filled
            missed = 1 - bought
        # 派现到账收盘才可用，开盘不提前占用。
        while receipts and min(receipts)[0] <= day:
            payment = min(receipts)
            receipts.remove(payment)
            income += payment[1]
        cash += income
        due -= income
        value = 0.0
        if held is not None:
            k = held.trade_j
            value = (
                (held.shares + (lock[1] if lock else 0)) * p.mark[t, k] / p.factor[t, k]
                if np.isfinite(p.factor[t, k]) and p.factor[t, k] > 0
                else held.last_value
            )
            held.last_value = value
            if not held.pending:
                why = ac.trigger(held, t)
                if why:
                    held.record.update(reason=why, signal_out=day)
                    held.pending = True
        elif cash > 0:
            r = manual.chosen(rule, day)
            i = t - ac.a.begin
            if r and ac.gates[r.market, i]:
                j = int(ac.series[r.entry, i])
                if j >= 0:
                    require(
                        not getattr(ac.a.risk, ac.scope)[t, j] and p.available[t, j],
                        "风险票入单",
                    )
                    pending = SimpleNamespace(
                        j=j, k=int(ac.theme[t, j]), w=int(ac.wave[t, j]), rule=r
                    )
        require(
            cash >= -1.0e-5 and np.isfinite(value) and not (sold and bought),
            "整手账户现金或仓位冲突",
        )
        if t >= first:
            history.append(
                dict(
                    day=day,
                    nav=(cash + due + value) / case.money,
                    available=cash,
                    due=due,
                    stock=value,
                    buys=bought,
                    sells=sold,
                    delays=delayed,
                    missed=missed,
                    partial=partial,
                    unmapped=unknown,
                    cost=fee,
                    income=income,
                    tax=tax,
                    turnover=filled_cash,
                )
            )
    return pd.DataFrame(history), pd.DataFrame(records)


def compact(h, o, case):
    first = case.start
    late = max(first, "20250101")
    full = metrics.period(h, o, first)
    cut = metrics.period(h, o, late)
    return {
        **full,
        "late_equity": cut["equity"],
        "late_dd": cut["dd"],
        "late_n": cut["n"],
        "y25": metrics.period(h, o, late, "20251231")["equity"],
        "y26": metrics.period(h, o, "20260101")["equity"],
        "partial": int(h.partial.sum()),
        "missed": int(h.missed.sum()),
        "delayed": int(h.delays.sum()),
        "cost": h.cost.sum(),
        "tax": h.tax.sum(),
        "div": h.income.sum(),
        "unmapped": int(h.unmapped.sum()),
        "allocated": o.deployed.mean() if len(o) else 0.0,
    }


def candidates(ac):
    from .verify_open import roll

    best = pd.read_csv(ac.root / "best.csv")
    byname = {w.objective: manual.Rule.from_row(w) for w in best.itertuples()}
    for name in (
        "steady24",
        "steady25",
        "return24",
        "risk24",
        "full",
        "steady",
        "limited",
        "dominant",
        "late",
    ):
        if name in byname:
            yield name, byname[name]
    yield "walk", roll(byname, "walk")


def study(ac, folder, book, choices, cases=CASES):
    records = []
    orders = []
    daily = []
    source = {}
    mapping = {}
    for name, r in choices:
        key = str(r)
        if key in source:
            mapping[name] = source[key]
            continue
        source[key] = name
        for case in cases:
            h, o = replay(ac, r, case, book)
            records.append(
                dict(
                    mode=ac.mode,
                    kind=ac.kind,
                    pool=ac.scope,
                    objective=name,
                    case=case.name,
                    **compact(h, o, case),
                )
            )
            daily.append(h.assign(objective=name, case=case.name))
            orders.append(o.assign(objective=name, case=case.name))
    for tag, items in [
        ("summary.csv", pd.DataFrame(records)),
        ("daily.parquet", metrics.joined(daily)),
        ("orders.parquet", metrics.joined(orders)),
    ]:
        clone = [
            items[items.objective == origin].assign(objective=name)
            for name, origin in mapping.items()
        ]
        table(folder / tag, metrics.joined([items, *clone]))
    print(
        ac.mode,
        ac.kind,
        ac.scope,
        len(records),
        int(sum(x["unmapped"] for x in records)),
        flush=True,
    )


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--pool", default="all")
    cli.add_argument("--kind", default="fixed")
    cli.add_argument("--modes", nargs="+", default=["online", "priority", "strict"])
    opt = cli.parse_args()
    init()
    book = calendar()
    ac = manual.Account(panel.assets())
    for mode in opt.modes:
        if opt.kind == "fixed":
            choices = [("fixed", reference.control(ac, opt.pool, mode).rule)]
        else:
            ac.attach(mode, opt.pool, opt.kind)
            require((ac.root / "acceptance.json").exists(), "尚未完成独立验收")
            choices = candidates(ac)
        study(ac, DIR / opt.pool / opt.kind / mode, book, choices)


if __name__ == "__main__":
    main()
