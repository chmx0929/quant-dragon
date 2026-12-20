"""逐一拒买、成对漏单、连日故障、移动到期日与相对贡献。目标不是事后删除亏损。"""

from __future__ import annotations

from itertools import combinations
from time import monotonic

import numpy as np
import pandas as pd

from . import design as d
from . import readouts as ro
from . import shocks as sh


def focus(jobs, deals):
    t = jobs.t
    start = jobs.lo
    names = jobs.tags
    targets = {}
    # 以已平仓正贡献成交为对象，不把期末持仓当赢家。
    for k, r in deals.items():
        chosen = r[(r.sell > 0) & (r.growth > 0)].nlargest(10, "growth")
        targets[k] = chosen.buy.to_numpy(int)
    rows = []
    for tag in names:
        custom = {}
        for n in (1, 2, 3, 5, 10):
            custom[f"own{n}"] = targets[tag][:n]
        for key in ("v4", "W", "Four_H_Kpair", "Four_H_G50", "Original"):
            custom["top_" + key] = targets[key][:3]
        custom["all_reference"] = np.unique(
            np.concatenate([targets[k][:3] for k in d.OLD])
        )
        custom["failure"] = [20241211, 20250218]
        custom["swap"] = [20241015, 20241024]
        custom["spring"] = [20260430, 20260512]
        custom["late2024"] = [20241024, 20241121]
        custom["two_fall"] = [20241121, 20250520]
        custom["independent"] = np.union1d(
            targets["Four_H_Kpair"][:3], targets[tag][:3]
        )
        # 由封存原账户诊断的日期只作事后路径重跑。
        events = jobs.empty(len(custom))
        for j, days in enumerate(custom.values()):
            ii = t.day.searchsorted(days)
            np.testing.assert_array_equal(t.day[ii], days)
            assert ii.min() >= start
            events[j, ii, 0] = -1
        for mode in ("matched", "joint", "late"):
            vals = jobs.many(tag, events, mode=mode)
            if mode == "matched":
                jobs.compare(tag, mode, events[2], vals[2])
            for (test, dates), row in zip(custom.items(), vals, strict=True):
                rows.append(
                    dict(
                        tag=tag,
                        mode=mode,
                        trial=test,
                        dates=" ".join(map(str, dates)),
                        **dict(zip(sh.FIELDS, row, strict=True)),
                    )
                )
    return pd.DataFrame(rows)


def blocks(jobs, source=ro):
    t = jobs.t
    buys = jobs.buys
    stock = t.code[buys - 1]
    out = []
    extremes = []
    both = []
    cases = []
    for case in ("day", "stock", "sale", "two", "halt2", "halt3", "halt5"):
        if case == "day":
            ix = np.array(buys)[:, None]
        elif case == "stock":
            ix = np.unique(stock)[:, None]
        elif case == "sale":
            ix = np.arange(jobs.lo + 1, jobs.n)[:, None]
        elif case == "two":
            ix = np.array(list(combinations(buys, 2)), np.int32)
        else:
            count = int(case[-1])
            ix = np.arange(jobs.lo, jobs.n - count + 1)[:, None] + np.arange(count)
        result = {tag: [] for tag in jobs.tags}
        for lo in range(0, len(ix), 256):
            now = ix[lo : lo + 256]
            x = jobs.empty(len(now))
            if case == "stock":
                i, j = np.where(now == stock[None, :])
                x[i, buys[j], 0] = -1
            elif case == "sale":
                x[np.arange(len(now)), now[:, 0], 1] = -1
            elif case.startswith("halt"):
                x[np.arange(len(now))[:, None], now, :2] = -1
            else:
                x[np.arange(len(now))[:, None], now, 0] = -1
            for tag in jobs.tags:
                result[tag].append(jobs.many(tag, x))
        for tag, path in result.items():
            y = np.vstack(path)
            base = source.overview().loc[tag]
            diff = y[:, 0] - base.gain
            val = sh.envelope(y)
            extremes.append(
                dict(
                    tag=tag,
                    test=case,
                    changed=int((np.abs(diff) > 1.0e-8).sum()),
                    worse=int((diff < -1.0e-8).sum()),
                    worse_dd=int((y[:, 1] > base.dd + 1.0e-10).sum()),
                    **val,
                )
            )
            for how, j in (
                ("min_gain", y[:, 0].argmin()),
                ("max_gain", y[:, 0].argmax()),
                ("draw", y[:, 1].argmax()),
                ("min_sr", y[:, 4].argmin()),
            ):
                name = (
                    " ".join(map(str, t.day[ix[j]]))
                    if case != "stock"
                    else str(jobs.env.a.names[ix[j, 0]])
                )
                cases.append(
                    dict(
                        tag=tag,
                        test=case,
                        target=how,
                        when=name,
                        **dict(zip(sh.FIELDS, y[j], strict=True)),
                    )
                )
            if case in ("day", "stock", "sale"):
                df = sh.rows(y)
                df["tag"] = tag
                df["test"] = case
                if case == "stock":
                    df["symbol"] = jobs.env.a.names[ix[:, 0]]
                else:
                    df["day"] = t.day[ix[:, 0]]
                    if case == "day":
                        df["symbol"] = jobs.env.a.names[stock]
                out.append(df)
            elif case == "two":
                original = source.overview().at[tag, "dd"]
                for j in np.argsort(-y[:, 1], kind="stable")[:5]:
                    both.append(
                        dict(
                            tag=tag,
                            first=t.day[ix[j, 0]],
                            second=t.day[ix[j, 1]],
                            base=original,
                            **dict(zip(sh.FIELDS, y[j], strict=True)),
                        )
                    )
        print("已验证", case, len(ix), "种日期或股票", flush=True)
    return dict(
        each=pd.concat(out, ignore_index=True),
        envelope=pd.DataFrame(extremes),
        worst=pd.DataFrame(cases),
        miss2=pd.DataFrame(both),
    )


def timing(jobs):
    t = jobs.t
    stamps = jobs.signals[t.leg[jobs.signals] == 0]
    shifts = []
    history = []
    events = jobs.empty(10)
    events[:, :, 3] = np.arange(101, 111)[:, None]
    for tag in jobs.tags:
        if tag not in jobs.spec:
            continue
        for mode in ("matched", "joint"):
            out = sh.rows(jobs.many(tag, events, mode=mode))
            out = out.assign(tag=tag, mode=mode, age=np.arange(1, 11))
            history.append(out)
        for delta in (-1, 1):
            a = jobs.empty(len(stamps))
            a[np.arange(len(a)), stamps, 3] = delta
            b = jobs.empty(len(a))
            for who, first, second in (("both", a, a), ("left", a, b), ("right", b, a)):
                out = sh.rows(jobs.many(tag, first, second))
                out = out.assign(
                    tag=tag,
                    side=who,
                    delta=delta,
                    signal=t.day[stamps],
                    buy=t.day[stamps + 1],
                    symbol=jobs.env.a.names[t.code[stamps]],
                )
                shifts.append(out)
    return dict(
        single_shift=pd.concat(shifts, ignore_index=True),
        age=pd.concat(history, ignore_index=True),
    )


def unilaterals(jobs, source=ro):
    out = []
    for label in ("buy", "sell"):
        days = jobs.buys if label == "buy" else np.arange(jobs.lo + 1, jobs.n)
        for lo in range(0, len(days), 256):
            ix = days[lo : lo + 256]
            a = jobs.empty(len(ix))
            a[np.arange(len(a)), ix, int(label == "sell")] = -1
            b = jobs.empty(len(a))
            for tag in jobs.tags:
                if tag in d.OLD[:3]:
                    continue
                for j, x, y in [(0, a, b), (1, b, a)]:
                    val = sh.rows(jobs.many(tag, x, y))
                    out.append(
                        val.assign(tag=tag, event=label, wallet=j, day=jobs.t.day[ix])
                    )
    raw = pd.concat(out, ignore_index=True)
    result = []
    for (tag, action, side), frame in raw.groupby(["tag", "event", "wallet"]):
        active = frame[(frame.gain - source.overview().at[tag, "gain"]).abs() > 1.0e-8]
        if not len(active):
            continue
        low = active.loc[active.gain.idxmin()]
        dd = active.loc[active.dd.idxmax()]
        result.append(
            dict(
                tag=tag,
                event=action,
                side=side,
                count=len(active),
                worst_gain=low.gain,
                miss=low.day,
                dd=dd.dd,
                danger=dd.day,
            )
        )
    return pd.DataFrame(result)


def differences(deals, source=ro):
    rows = []
    attr = []
    for tag, r in deals.items():
        for key in ("v4", "Four_H_Kpair", "Four_H_G50"):
            if key == tag:
                continue
            prior = deals[key]
            fields = "buy signal name symbol leg sell cost fraction ret growth".split()
            x = r[fields].merge(
                prior[fields],
                how="outer",
                on=["signal", "buy", "symbol", "name", "leg"],
                suffixes=("_new", "_old"),
                indicator="group",
                validate="1:1",
            )
            x["delta"] = x.growth_new.fillna(0.0) - x.growth_old.fillna(0.0)
            x["tag"] = tag
            x["base"] = key
            np.testing.assert_allclose(
                x.delta.sum(),
                np.log1p(source.overview().at[tag, "gain"])
                - np.log1p(source.overview().at[key, "gain"]),
                atol=1.0e-10,
            )
            attr.append(x)
            for name, sub in x.groupby("group", observed=True):
                rows.append(
                    dict(
                        tag=tag,
                        base=key,
                        side=str(name),
                        n=len(sub),
                        change=sub.delta.sum(),
                        leaders=sub.loc[sub.leg.eq(0), "delta"].sum(),
                        breakouts=sub.loc[sub.leg.eq(1), "delta"].sum(),
                    )
                )
    return dict(compare=pd.DataFrame(rows), sources=pd.concat(attr, ignore_index=True))


def run(env):
    ro.attach(env)
    started = monotonic()
    jobs = sh.Tests(env, ro.ALL)
    deals = ro.split("deals")
    tables = differences(deals)
    tables.update(group=focus(jobs, deals))
    print("分组删单重跑", len(tables["group"]), flush=True)
    tables.update(timing(jobs))
    tables.update(blocks(jobs))
    tables["unilateral"] = unilaterals(jobs)
    print("遗漏与时钟", round(monotonic() - started, 1), "s", flush=True)
    return tables, {"each", "single_shift", "sources", "group"}
