"""披露当晚重列候选，早间只取消。仅用事件已可得的时点重新走新旧订单。"""

import argparse
import json
from time import perf_counter
import numpy as np
import pandas as pd
from . import (
    bank,
    basket,
    blend_grid as bg,
    cohorts,
    counter,
    gross,
    manual,
    pool,
    reference,
    vesting,
)
from .common import init, table, dump, digest
from ..settings import require

DIR = vesting.DIR
ONLINE = "线上"
MAIN = [ONLINE, *counter.STRATEGIES[:3]]


def periods(p, q, days=60, conditions=True, uncertain=False, both=False):
    """日期区间含首尾。早晨按买入日，收盘同时看计划买入日和信号日本身。"""
    close = np.zeros_like(p.available, dtype=bool)
    opened = np.zeros_like(close)
    stamps = np.array(p.days)
    use = q[q.code.isin(p.col)]
    if not uncertain:
        use = use[~use.estimated]
    if not conditions:
        use = use[use.kind.ne("条件")]
    cols = ["code", "kind", "close_seen", "open_seen", "first", "alternate"]
    for x in use[cols].drop_duplicates().itertuples(index=False):
        j = p.col[x.code]
        first = min(x.first, x.alternate) if both else x.first
        last = max(x.first, x.alternate) if both else x.first
        lo = stamps.searchsorted(pool.plus(first, -30))
        hi = stamps.searchsorted(
            pool.plus(last, 30 if x.kind == "条件" else days), side="right"
        )
        if lo >= hi:
            continue
        h = max(lo, stamps.searchsorted(x.open_seen))
        if h < hi:
            opened[h:hi, j] = True
        t = max(lo - 1, stamps.searchsorted(x.close_seen), 0)
        if t < hi:
            close[t:hi, j] = True
    return close, opened


def load(prefix):
    f = DIR / (prefix + "_vesting.csv")
    require(
        digest(f) == json.loads(f.with_suffix(".json").read_bytes())["hash"],
        "解锁原件提取变动",
    )
    return pd.read_csv(
        f,
        dtype={
            k: str
            for k in ["code", "kind", "close_seen", "open_seen", "first", "alternate"]
        },
        keep_default_na=False,
    )


def scenarios(a, inputs, legal):
    p = a.p
    blank = np.zeros_like(p.available, dtype=bool)
    yield "原始", blank, blank
    if legal is not None:
        yield "立案原文", *legal
    for tag, options in [
        ("仅起点", dict(days=0)),
        ("期限60天", dict(conditions=False)),
        ("条件及60天", {}),
        ("条件及90天", dict(days=90)),
        ("授予及登记60天", dict(both=True)),
        ("授予及登记估计", dict(uncertain=True, both=True)),
        ("完整年度压力", dict(days=365, both=True, uncertain=True)),
    ]:
        x, y = periods(p, inputs, **options)
        yield tag, x, y
        if legal is not None:
            yield "立案及" + tag, x | legal[0], y | legal[1]


def starts(b, year):
    return max(0, b.stamp(str(year) + "0101") - 1)


def reference_values():
    folder = gross.DIR
    solo = pd.read_csv(
        folder / "fixed/controls.csv", float_precision="round_trip"
    ).assign(algo=ONLINE)
    rest = pd.read_csv(folder / "duo/comparison.csv", float_precision="round_trip")
    return pd.concat([solo, rest[rest.algo.isin(MAIN[1:])]], ignore_index=True)


def compare(a, folder, choices):
    begin = perf_counter()
    data, series = counter.context(a, None)
    lab = counter.Laboratory(a, data)
    base = a.risk.all
    valid = a.p.valid
    account = manual.Account(a)
    combined = []
    orders = []
    dailies = []
    blocks = []
    observed = []
    primary = None
    for label, at_close, at_open in choices:
        a.p.valid = valid & ~at_open
        a.risk.all = base | at_close
        flags = next(counter.effects(data, len(a.names) - 1))
        flags.eligible &= ~at_close[data.t, data.j, None]
        picks, theme = counter.choose(series, flags)
        sold = lab.dates(picks, theme)
        r, i = np.where(picks >= 0)
        cancel = at_open[i + a.begin + 1, picks[r, i]]
        sold[r[cancel], i[cancel]] = -1
        b = lab.make(picks, theme, sold)
        rule = reference.set_control(account, "all")
        proposals = np.vstack([picks, account.series])
        if primary is None:
            primary = proposals.copy()
            require(
                np.array_equal(lab.ref, picks) and np.array_equal(lab.sold, sold),
                "未叠加风险时策略有差异",
            )
        blocks.append(
            dict(
                case=label,
                eligible=int(
                    (
                        ~base[a.begin : a.stop]
                        & at_close[a.begin : a.stop]
                        & a.p.available[a.begin : a.stop]
                    ).sum()
                ),
                changed=int((proposals != primary).sum()),
                cancels=int(cancel.sum()),
            )
        )
        observed.append(proposals)
        for year in range(2022, 2027):
            start = starts(b, year)

            def add(tag, h, o):
                settings = dict(case=label, begin=year, algo=tag)
                result = gross.measure(h, o)
                combined.append(dict(**settings, **result))
                dailies.append(h[["day", "nav"]].assign(**settings))
                if len(o):
                    t, j = o.t.to_numpy(int), o.j.to_numpy(int)
                    require(not a.risk.all[t, j].any(), "收盘时已排除的股票仍在计划")
                    ok = o.entry.ne("").to_numpy()
                    require(
                        not at_open[t[ok] + 1, j[ok]].any(), "次晨新增风险流入成交记录"
                    )
                    orders.append(o.assign(**settings))
                return result

            h, o = gross.exact(account, rule, begin=a.begin + start, keep_misses=True)
            add(ONLINE, h, o)
            all0 = basket.run_all(b, lab.design, theme, start=start)
            results = bank.summarize(all0)
            for k, tag in enumerate(counter.STRATEGIES):
                o = basket.verify(b, lab.design, theme, k, start, b.size[1])
                nav, _, _, _ = basket.unit(b, lab.design, theme, k, start, b.size[1])
                result = add(tag, pd.DataFrame(dict(day=b.dates[start:], nav=nav)), o)
                if result["n"]:
                    require(
                        all(
                            abs(result[v] - results.at[k, v]) < 1.0e-8
                            for v in gross.METRICS
                        ),
                        "检验账户差异",
                    )
        print(label, blocks[-1], round(perf_counter() - begin, 1), flush=True)
    a.risk.all = base
    a.p.valid = valid
    summary = pd.DataFrame(combined)
    old = summary[summary.case.eq("原始")].merge(
        reference_values(), on=["begin", "algo"], suffixes=("", "_old")
    )
    require(
        len(old) == 20
        and all(
            np.allclose(old[c], old[c + "_old"], rtol=1.0e-10, atol=1.0e-10)
            for c in gross.METRICS
        ),
        "零附加风险未复现",
    )
    table(folder / "accounts.csv", summary)
    table(folder / "daily.parquet", pd.concat(dailies, ignore_index=True))
    table(folder / "orders.parquet", pd.concat(orders, ignore_index=True))
    table(folder / "changes.csv", pd.DataFrame(blocks))
    np.save(folder / "proposals.npy", np.stack(observed))
    dump(
        folder / "audit.json",
        dict(
            rows=len(summary),
            tested=len(blocks),
            hashes={
                name: digest(folder / name)
                for name in (
                    "accounts.csv",
                    "daily.parquet",
                    "orders.parquet",
                    "proposals.npy",
                )
            },
        ),
    )
    print("verified", len(summary), flush=True)


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--prefix", choices=["partial", "verified"], default="verified")
    cli.add_argument("--legal", action="store_true")
    cli.add_argument("--smoke", action="store_true")
    opts = cli.parse_args()
    init()
    with bg.active("lagged"):
        a = cohorts.augment(bg.sources("lagged"))
        folder = DIR / ("review_" + opts.prefix + ("_cases" if opts.legal else ""))
        q = load(opts.prefix)
        legal = None
        if opts.legal:
            from . import regulatory

            legal = regulatory.masks(a, opts.prefix)
        choices = scenarios(a, q, legal)
        if opts.smoke:
            choices = [next(choices), next(choices)]
            folder = folder / "smoke"
        compare(a, folder, choices)


if __name__ == "__main__":
    main()
