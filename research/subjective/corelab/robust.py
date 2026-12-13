"""冻结方案与事后排名的压力检验。所有删样本和替代参数都单独展示。"""

from __future__ import annotations

from collections import Counter
from itertools import product

import numpy as np
import pandas as pd

from . import account, ledger
from .census import evidence
from .common import DICT, END, OUT, PERIODS, PRIMARY, RULE, SLOTS, period, read, save
from .grid import cache, compact, init, single_params
from .verify import one


def summarize(nav, detail):
    closed = np.array([h["ret"] for h in detail if h["reason"] != "mark"])
    return dict(
        total=100 * (nav[-1] - 1),
        dd=100 * (1 - nav / np.maximum.accumulate(nav)).max(),
        closed=len(closed),
        wins=int((closed > 1e-8).sum()),
        win=100 * (closed > 1e-8).mean() if len(closed) else None,
        open=len(detail) - len(closed),
    )


def stress(p, index, candidates, rule, when, detail, wave=None):
    bounds = period(p.days, *PERIODS[when])
    per_stock = Counter()
    per_date = Counter()
    for h in detail:
        per_stock[h["stock"]] += h["profit"]
        per_date[h["entry"]] += h["profit"]
    top = [k for k, v in per_stock.most_common(3) if v > 0]
    days = [k for k, v in per_date.most_common(3) if v > 0]
    for name, opt in (
        ("基准", {}),
        ("剔净贡献前三股", dict(skip_codes=top)),
        ("禁净贡献前三入场日", dict(skip_dates=days)),
        ("信号延后一交易日", dict(delay=1)),
        ("按开盘价用满预算", dict(no_reserve=True)),
        ("放开同行业数量", dict(group_cap=False)),
        *(
            (f"禁{yr}年开仓", dict(skip_dates=set(np.flatnonzero(p.years == yr))))
            for yr in range(2022, 2027)
            if when == "long"
        ),
    ):
        trace, tr, _, _ = ledger.replay(
            p, index, candidates, rule, bounds, wave=wave, **opt
        )
        yield dict(variant=name, **summarize(trace[:, 0], tr))


def annually(p, ticks, trades):
    i, j, _ = period(p.days, *PERIODS["long"])
    dat = p.days[i:j]
    before = 1.0
    for yr in range(2022, 2027):
        ix = p.years[i:j] == yr
        nav = np.r_[before, ticks[ix, 0]]
        clos = [h for h in trades if h["exit"] >= 0 and p.years[h["exit"]] == yr]
        wins = sum(h["ret"] > 1e-8 for h in clos)
        yield dict(
            year=yr,
            total=(nav[-1] / nav[0] - 1) * 100,
            closed=len(clos),
            wins=wins,
            dd=(1 - nav / np.maximum.accumulate(nav)).max() * 100,
            open=int(ticks[ix, 2][-1]),
            win=wins * 100 / len(clos) if clos else None,
            dates=len({h["entry"] for h in clos}),
            first=dat[ix][0],
            last=dat[ix][-1],
            end_nav=nav[-1],
        )
        before = nav[-1]


def rolling(p, z, archive, built, rule, market):
    for yr, month in product(range(2022, 2027), (1, 4, 7, 10)):
        start = max(f"{yr}{month:02d}01", PERIODS["long"][0])
        i = int(np.searchsorted(p.days, start))
        for span in ("end", "250"):
            if span == "250" and i + 250 > len(p.days):
                continue
            end = END if span == "end" else p.days[i + 249]
            pair = period(p.days, start, end)
            val, trace, tr = account.run(
                single_params(rule), p, pair, market, archive[2], built, True
            )
            yield dict(
                start=p.days[i],
                end=end,
                span=span,
                **dict(zip(account.FIELDS, val, strict=True)),
            )


def resample(ticks, trades, seed=20261213, n=5000):
    """以连续20个市场日为块重抽日收益。胜率将同入场日视为一个簇。"""
    rng = np.random.default_rng(seed)
    nav = ticks[:, 0]
    ret = np.log(nav / np.r_[1, nav[:-1]])
    blocks = (
        rng.integers(0, len(nav), size=(n, (len(nav) + 19) // 20))[:, :, None]
        + np.arange(20)
    ) % len(nav)
    draws = np.expm1(ret[blocks.reshape(n, -1)[:, : len(nav)]].sum(axis=1)) * 100
    dates = Counter()
    wins = Counter()
    for h in trades:
        if h["reason"] != "mark":
            dates[h["entry"]] += 1
            wins[h["entry"]] += int(h["ret"] > 1e-8)
    if not dates:
        return {}
    ids = rng.integers(0, len(dates), size=(n, len(dates)))
    rates = np.asarray([wins[d] for d in dates])[ids].sum(axis=1) / np.asarray(
        list(dates.values())
    )[ids].sum(axis=1)
    return dict(
        bootstrap=n,
        days=len(dates),
        win_lower=np.percentile(rates, 2.5) * 100,
        win_upper=np.percentile(rates, 97.5) * 100,
        return_lower=np.percentile(draws, 2.5),
        return_upper=np.percentile(draws, 97.5),
        loss_fraction=100 * (draws < 0).mean(),
    )


def variations(rule, p, z, arch, built, market):
    for k in RULE:
        for v in range(len(DICT[k])) if k != "slots" else SLOTS:
            alt = dict(rule, **{k: v})
            choice = (
                built
                if k not in ("event", "role", "age", "entry", "rank")
                else compact(p, arch[0], arch[2], alt)
            )
            for w in ("long", "review", "short"):
                bounds = period(p.days, *PERIODS[w])
                val, _, _ = account.run(
                    single_params(alt), p, bounds, market, arch[2], choice, True
                )
                yield dict(
                    dimension=k,
                    value=v,
                    label=DICT[k][v] if DICT[k] else str(v),
                    default=v == rule[k],
                    period=w,
                    **dict(zip(account.FIELDS, val, strict=True)),
                    win=val[4] * 100 / val[3] if val[3] else None,
                )


def robust(threads=8):
    evidence()
    recipes = read(OUT / "leaders.json")["paths"]
    check = pd.read_csv(OUT / "leaders.csv", encoding="utf-8-sig").set_index("label")
    p, z = init(END, threads)
    tables = {
        k: []
        for k in (
            "stress",
            "annual",
            "directions",
            "starts",
            "sensitivity",
            "bootstrap",
            "descriptive",
        )
    }
    for src in (*PRIMARY, "ths"):
        arch = cache(p, src)
        market = z, account.segments(arch[2])
        for label, v in recipes.items():
            rule = v["rule"]
            built = compact(p, arch[0], arch[2], rule)
            if src in PRIMARY and label in ("frozen", "balanced"):
                tables["starts"].extend(
                    dict(source=src, variant=label, **x)
                    for x in rolling(p, z, arch, built, rule, market)
                )
                tables["sensitivity"].extend(
                    dict(source=src, variant=label, **x)
                    for x in variations(rule, p, z, arch, built, market)
                )
            for w in PERIODS if src in PRIMARY else ("short",):
                directory = (
                    OUT / "descriptive" / label / src / w if label != "frozen" else None
                )
                result, ticks, detail = one(
                    rule, p, z, arch, w, directory, market, built
                )
                kind = dict(source=src, strategy=label, period=w)
                tables["descriptive"].append({**kind, **result})
                if w == "long":
                    for k in ("closed", "total", "dd", "open", "win"):
                        np.testing.assert_allclose(
                            result[k],
                            check.loc[label, src + "_" + k],
                            atol=1e-7,
                            rtol=0,
                        )
                    tables["annual"].extend(
                        {**kind, **x} for x in annually(p, ticks, detail)
                    )
                if w in ("long", "review") and label in ("frozen", "balanced"):
                    tables["stress"].extend(
                        {**kind, **x}
                        for x in stress(p, arch[2], built[0], rule, w, detail)
                    )
                    tables["bootstrap"].append({**kind, **resample(ticks, detail)})
                if w == "long" and label in ("frozen", "balanced"):
                    for fixed in range(18):
                        for slots in SLOTS:
                            alt = dict(rule, exit=fixed, slots=slots)
                            fast, _, _ = account.run(
                                single_params(alt),
                                p,
                                period(p.days, *PERIODS[w]),
                                market,
                                arch[2],
                                built,
                                True,
                            )
                            tables["directions"].append(
                                dict(
                                    **kind,
                                    slots=slots,
                                    exit=fixed,
                                    win=100 * fast[4] / fast[3] if fast[3] else None,
                                    **dict(zip(account.FIELDS, fast, strict=True)),
                                )
                            )
            print("逐日复核及压力测试", src, label, flush=True)
    for name, rows in tables.items():
        pd.DataFrame(rows).to_csv(
            OUT / (name + ".csv"), encoding="utf-8-sig", index=False
        )
    save(
        OUT / "trace_checks.json",
        dict(
            count=len(tables["descriptive"]),
            days=sum(x["days"] for x in tables["descriptive"]),
            trades=int(sum(x["count"] for x in tables["descriptive"])),
            error=max(x["error"] for x in tables["descriptive"]),
        ),
    )
