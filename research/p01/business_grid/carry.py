"""每年仅用此前数据选参。年末继续保留仓位、在途开仓、延期卖出和确认中的信号。"""

import argparse
from copy import copy
import numpy as np
import pandas as pd

from . import (
    annual,
    audit,
    design,
    events,
    full_cross,
    halt,
    replay,
    risk_view,
    summarize,
    walk,
)
from .attribution import CORE
from .settings import OUT, check, require

DIR = OUT / "carry"


def limits(a):
    return [
        *[
            next(t for t in range(a.begin, a.stop) if a.p.days[t].startswith(str(y)))
            for y in annual.YEARS
        ],
        a.stop,
    ]


def window(x, lo, hi):
    z = copy(x)
    t = x.signals[:, 0]
    args = list(x.buy_args)
    args[2] = np.stack([seq[(t[seq] >= lo) & (t[seq] < hi)] for seq in args[2]])
    z.buy_args = tuple(args)
    return z


def continuous(x, bs, ss):
    a = x.a
    cuts = limits(a)
    first = cuts[0]
    cash = 1.0
    paths = []
    orders = []
    schedule = []
    for k, (year, buy, sell) in enumerate(zip(annual.YEARS, bs, ss, strict=True)):
        end = cuts[k + 1]
        require(cuts[k] <= first < end, "持仓跨越整年，需单独处理")
        # 只让该年可选的信号发新单。跨年后仍用原退出规则，直至可以做下一次收盘决策。
        h, o = audit.trace(window(x, first, end), buy, sell, start=first)
        pending = 0
        if end < a.stop:
            free = (h.positions + h.bids + h.watching + h.pending) == 0
            eligible = np.flatnonzero(free & (h.day >= a.p.days[end]))
            require(
                len(eligible) > 0 and (o.signal < a.p.days[end]).all(),
                "到期前不能清算旧规则",
            )
            last = int(eligible[0])
            pending = int(
                h.loc[end - first - 1, ["positions", "bids", "watching"]].sum()
            )
            require(
                not h.buys.iloc[last + 1 :].any()
                and not h.sells.iloc[last + 1 :].any(),
                "关闭新开后仍出现交易",
            )
            h = h.iloc[: last + 1].copy()
        h[["nav", "cash"]] *= cash
        if len(o):
            o["spent"] *= cash
        o["selection_year"] = year
        orders.append(o)
        # 旧规则的最后一个空仓收盘可以用新规则提计划。该日卖出与放弃数仍归旧账。
        if paths:
            past = paths[-1].iloc[-1]
            require(
                past.day == h.day.iloc[0]
                and not past.positions
                and not past.bids
                and not past.watching
                and not h.buys.iloc[0]
                and not h.sells.iloc[0]
                and abs(past.nav - h.nav.iloc[0]) < 1.0e-10,
                "切换时的仓位或现金错位",
            )
            for key in ("sells", "missed", "delayed"):
                h.loc[0, key] = past[key]
            paths[-1] = paths[-1].iloc[:-1]
        guard = dict(
            year=year,
            begin=a.p.days[cuts[k]],
            first=a.p.days[first],
            delay=first - cuts[k],
            outstanding_at_cut=pending,
            orders=len(o),
        )
        schedule.append(guard)
        first = a.p.pos[h.day.iloc[-1]]
        cash = h.nav.iloc[-1]
        paths.append(h)
    whole = pd.concat(paths, ignore_index=True)
    trades = pd.concat([z for z in orders if len(z)] or [orders[0]], ignore_index=True)
    require(
        whole.day.tolist() == a.p.days[cuts[0] : a.stop]
        and not trades.signal.duplicated().any()
        and whole.buys.sum() == trades.entry.notna().sum()
        and whole.sells.sum() == trades.exit.notna().sum()
        and not (whole.buys & whole.sells).any(),
        "跨年订单不平衡",
    )
    if not whole.positions.iloc[-1]:
        require(
            abs(np.prod(1.0 + trades.net.dropna()) - whole.nav.iloc[-1]) < 1.0e-8,
            "跨年持仓净值不符",
        )
    return whole, trades, pd.DataFrame(schedule)


def reselect(x, training, b, s):
    t = training[training["mode"] == x.mode].sort_values("test_year")
    require(
        t.test_year.tolist() == list(annual.YEARS)
        and np.array_equal(t.threshold, annual.MINIMUM),
        "年度选择不全",
    )
    bs, ss = summarize.parameters(t, b, s)
    for j, row in enumerate(t.itertuples()):
        stop = limits(x.a)[j]
        # 此处账户从第一天起重放到年末为止，不能引用之后的确认、成交或卖出价格。
        h, o = audit.trace(x, bs[j], ss[j], until=stop)
        require(
            abs(h.nav.iloc[-1] - row.train) < 1.0e-9
            and o.net.notna().sum() >= row.threshold,
            "已选年度门槛与截断重放不符",
        )
    return bs, ss


def restart(x, bs, ss, folder, src):
    paths = []
    trades = []
    cash = 1.0
    for year, buy, sell in zip(annual.YEARS, bs, ss, strict=True):
        h, o = walk.replay_annual(x, year, src, buy, sell, folder / "resets")
        h[["nav", "cash"]] *= cash
        if len(o):
            o["spent"] *= cash
        cash = h.nav.iloc[-1]
        o["selection_year"] = year
        paths.append(h)
        trades.append(o)
    return pd.concat(paths, ignore_index=True), pd.concat(
        [v for v in trades if len(v)] or [trades[0]], ignore_index=True
    )


def one(a, key, scenario, other):
    large = key == "cross"
    if large:
        require(scenario == "standard", "全交叉年度选择只覆盖原历史口径")
        source = OUT / "paired_cross" / other / "annual_best.csv"
    else:
        source = walk.ROOT / scenario / "training.csv"
    table = pd.read_csv(source)
    if not large:
        table["stock_id"] = full_cross.DEFAULT
    modes = ("online", other) if large else CORE
    b, s = design.grid("strategy")
    folder = DIR / (f"cross_{other}" if large else scenario)
    replay.persist(folder, "training", summarize.describe(table, b, s))
    tapes = {m: events.tape(a, m, stock=large) for m in modes}
    args = {m: reselect(x, table, b, s) for m, x in tapes.items()}
    args["fixed"] = ([design.BUY0] * 4, [design.SELL0] * 4)
    rows = []
    schedules = []
    for src, (bs, ss) in args.items():
        for dest, x in tapes.items():
            h, o, schedule = continuous(x, bs, ss)
            if src == "fixed":
                hh, oo = audit.trace(x, design.BUY0, design.SELL0, start=limits(a)[0])
                require(
                    np.allclose(h.nav, hh.nav, rtol=0, atol=1.0e-10)
                    and o.signal.equals(oo.signal)
                    and o.code.equals(oo.code)
                    and o.exit.equals(oo.exit),
                    "原参数应与整段账户完全对齐",
                )
            loc = folder / src / dest
            replay.persist(loc, "nav", h)
            replay.persist(loc, "orders", o)
            annual_data = audit.slices(h, o)
            replay.persist(loc, "periods", annual_data.reset_index())
            schedules.append(schedule.assign(source=src, mode=dest))
            r, t = restart(x, bs, ss, folder, src)
            z = audit.summary(r, t)
            if not large:
                ref = pd.read_csv(walk.ROOT / scenario / "summary.csv")
                ref = ref[(ref.source == src) & (ref["mode"] == dest)].iloc[0]
                require(
                    abs(z["equity"] - ref.equity) < 1.0e-9 and z["n"] == ref.n,
                    "重启方案与年度网格不一致",
                )
            rows.append(
                dict(
                    source=src,
                    mode=dest,
                    **audit.summary(h, o),
                    **halt.stopped(h, o),
                    reset=z["equity"],
                    reset_dd=z["dd"],
                    reset_n=z["n"],
                    **{
                        str(y): annual_data.at[str(y), "equity"] - 1
                        for y in annual.YEARS
                    },
                )
            )
    data = pd.DataFrame(rows)
    replay.persist(folder, "switches", pd.concat(schedules, ignore_index=True))
    replay.persist(folder, "summary", data)
    print(folder, flush=True)
    print(
        data[(data.source == data["mode"]) | (data.source == "fixed")][
            ["source", "mode", "n", "equity", "dd", "limited_equity", "reset"]
        ]
        .round(5)
        .to_string(index=False),
        flush=True,
    )


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("stage", choices=("grid", "cross"))
    cli.add_argument("--mode", choices=("joint_fin", "joint"), default="joint_fin")
    opt = cli.parse_args()
    check()
    a = events.assets()
    events.with_book(a, "base")
    one(a, opt.stage, "standard", opt.mode)
    if opt.stage == "grid":
        cuts = pd.read_csv(risk_view.ROOT / "cuts.csv")
        for scenario in risk_view.SCENARIOS:
            with risk_view.restricted(
                cuts.loc[cuts.scenario == scenario, "rid"].to_numpy()
            ):
                one(a, opt.stage, scenario, opt.mode)


if __name__ == "__main__":
    main()
