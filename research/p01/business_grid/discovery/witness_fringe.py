"""在原有证据层和市场开关的邻域重新选股。每次单边或双边只改变同一个参数。"""

import argparse
from time import perf_counter
from types import SimpleNamespace
import numpy as np
import pandas as pd
from numba import njit, prange
from . import (
    bank,
    decision_cross as dc,
    decision_set as ds,
    nested,
    pair_clock as clock,
    pair_cross as pc,
    rank_train as tr,
    tape_check as tc,
    utility,
    witness_axes as wa,
    witness_history as wh,
)
from .common import init, table, dump, digest
from ..settings import require

DIR = wh.DIR / "sensitivity"
CANDIDATE = "X66_1_0"


def matrix(b, allowed, approved):
    z = wa.attach(b.z)
    # 所有入场门槛都先在完整同日池上取第一名，再过滤日期和次晨的否决项。
    candidate, limits, sold = [], [], []
    legs = {}
    bases = {}
    lookup = {}
    rows = []
    specs = []
    byday = tuple(wa.market_options(z))
    for i, leg in b.sides.iterrows():
        d, layer, lim, exit_id, line = (
            int(leg[c]) for c in ["branch", "layer", "cap", "sell", "line"]
        )
        if (d, layer) not in lookup:
            lookup[d, layer] = wa.widths(z, d, allowed, layer)
        widths = lookup[d, layer]
        center = widths[line]
        legs[i] = []

        def append(group, key, v, near, ids, gate=33, cap=None):
            k = len(limits)
            limits.append(lim if cap is None else cap)
            sold.append(exit_id)
            candidate.append(np.where(z.gates[gate], ids, -1))
            if group == "center":
                bases[i] = k
            else:
                legs[i].append((group, key, v, near, k))
            specs.append((i, group, key, v, near, k))
            return k

        append("center", "base", 0, False, center)
        nearby = wa.adjacent(z.menu, line)
        for k, ids in enumerate(widths):
            if k != line:
                append("width", "line", k, nearby[k], ids)
        for group, key, v, near, ids in wa.conditions(
            z, d, line, allowed, layer, center
        ):
            append(group, key, v, near, ids)
        for cap, near in wa.cap_choices(lim):
            append("cap", "gap", cap, near, center, cap=cap)
        for k, near in byday:
            append("market", "gate", k, near, center, gate=k)
    index = np.stack(candidate).astype(np.int32)
    candidate.clear()
    lookup.clear()
    symbols, exits = tc.fills(z, index, approved, limits, sold)
    roots = np.array(list(bases.values()))
    require(
        np.array_equal(index[roots], b.pos.ids)
        and np.array_equal(symbols[roots], b.pos.p)
        and np.array_equal(exits[roots], b.pos.s),
        "基准选择变化",
    )
    settings, flips = wa.states(z)
    signals = np.vstack([z.switches, flips])
    for k, rule in b.methods.iterrows():
        first, second, gate = rule.yes, rule.no, rule.state
        f, g = bases[first], bases[second]
        reference = len(rows)

        def add(leg, group, var, v, local, p=f, q=g, flag=gate):
            rows.append((k, leg, group, var, v, local, p, q, flag, reference))

        add("both", "center", "base", 0, False)
        bothmarket = {}
        for name, key, v, near, path in legs[first]:
            add("yes", name, key, v, near, p=path)
            if name == "market":
                bothmarket[v] = path
        for name, key, v, near, path in legs[second]:
            add("no", name, key, v, near, q=path)
            if name == "market":
                add("both", name, key, v, near, p=bothmarket[v], q=path)
        for item in settings.itertuples():
            add(
                "both",
                "switch",
                item.family,
                item.Index,
                wa.nearby(gate, item),
                flag=len(z.switches) + item.path,
            )
    frame = pd.DataFrame(
        rows,
        columns=[
            "method",
            "leg",
            "group",
            "param",
            "value",
            "near",
            "yes",
            "no",
            "state",
            "control",
        ],
    )
    frame.insert(0, "algo", b.methods.algo.to_numpy()[frame.method])
    frame.index.name = "variant"
    chart = pd.DataFrame(
        specs, columns=["leg", "group", "param", "value", "near", "position"]
    )
    return SimpleNamespace(
        prices=(symbols, exits, z.opening, z.mark),
        index=index,
        gates=signals,
        cases=frame,
        gatespec=settings,
        labels=chart,
        base=roots,
    )


def plan(y):
    return y.cases[["yes", "no", "state", "control"]].to_numpy(np.int32)


@njit(cache=True, parallel=True)
def accounts(spec, switches, p, s, op, mk, start, stop):
    a = np.empty((len(spec), 8), np.float64)
    for i in prange(len(spec)):
        first, second, flag, ctrl = spec[i]
        old, other, prior, _ = spec[ctrl]
        eq = peak = 1.0
        fall = 0.0
        n = won = 0
        blocked = ref = start
        changes = picks = common = exposed = 0
        for t in range(start, stop - 1):
            k = first if switches[flag, t] else second
            original = old if switches[prior, t] else other
            j = p[k, t]
            previous = p[original, t]
            if previous != j:
                changes += 1
            live = s[k, t] >= 0 and t >= blocked and eq > 0.0
            same = s[original, t] >= 0 and t >= ref
            if same:
                ref = s[original, t]
            if live:
                end = s[k, t]
                last = min(stop, end)
                common += int(
                    same and j == previous and min(stop, s[original, t]) == last
                )
                picks += 1
                entry = eq
                units = eq / op[t + 1, j]
                for d in range(t + 1, last):
                    value = units * mk[d, j]
                    peak = max(peak, value)
                    fall = max(fall, 1.0 - value / peak)
                    exposed += 1
                    eq = value
                if end < stop:
                    eq = units * op[end, j]
                    n += 1
                    won += int(eq > entry * (1.0 + 1.0e-12))
                    peak = max(peak, eq)
                    fall = max(fall, 1.0 - eq / peak)
                blocked = end
        a[i, 0] = n
        a[i, 1] = won
        a[i, 2] = eq
        a[i, 3] = fall
        a[i, 4] = changes
        a[i, 5] = picks
        a[i, 6] = common
        a[i, 7] = exposed
    return a


def compare(z, y, spec, start, stop, stats):
    grid = np.unique(
        np.r_[y.cases.control.unique(), np.linspace(0, len(spec) - 1, 191, dtype=int)]
    )
    cases = spec[grid]
    route = np.where(y.gates[cases[:, 2]], cases[:, 0, None], cases[:, 1, None])
    target = tr.simulate(route, np.ones_like(route, bool), *y.prices, start, stop)
    exact = bank.observe(*target, 0, stop - start)
    require(
        np.allclose(exact, stats[grid, :4], atol=1.0e-10, rtol=1.0e-10)
        and np.isfinite(stats).all(),
        "扰动路径与逐日记账不一致",
    )
    return len(grid)


COLS = ["n", "w", "equity", "dd", "signals", "executed", "shared", "holding"]


def evaluate(z, y):
    spec = plan(y)
    checks = 0
    allstats = []
    for tag, (old, years, _) in pc.SAMPLES.items():
        if (z.stage == "past") != old:
            continue
        starts, stop = clock.aligned(z, tag)
        for yr, start in zip(years, starts, strict=True):
            raw = accounts(spec, y.gates, *y.prices, start, stop)
            checks += compare(z, y, spec, start, stop, raw)
            result = pd.DataFrame(raw, columns=COLS)
            for k in ("n", "w", "signals", "executed", "shared", "holding"):
                result[k] = result[k].astype(np.int16)
            result["win"] = result.w / result.n.replace(0, np.nan)
            result["combined"] = utility.frame(result)[:, 0]
            result["retained"] = result.executed.to_numpy()[spec[:, 3]]
            result["changed"] = result.executed + result.retained - 2 * result.shared
            require(
                (result.changed >= 0).all()
                and result.iloc[np.unique(spec[:, 3])].changed.eq(0).all(),
                "交易重合有误",
            )
            result["variant"] = np.arange(len(result), dtype=np.int32)
            result["period"] = tag
            result["begin"] = yr
            allstats.append(result)
    return pd.concat(allstats, ignore_index=True), checks


def build(case, stage):
    b = wh.read(case, stage)
    z = b.z
    allowed, approved = (
        ds.available(z, 2) if case == "base" else ds.evidence(z, dc.PRIMARY[case])
    )
    return z, matrix(b, allowed, approved)


def run(case, stage):
    now = perf_counter()
    root = DIR / case / stage
    z, y = build(case, stage)
    print(
        stage,
        len(y.cases),
        len(y.labels),
        len(y.gates),
        round(perf_counter() - now, 2),
        flush=True,
    )
    stats, checks = evaluate(z, y)
    data = y.cases.reset_index()
    store = stats[stats.period.eq(stage) & stats.variant.isin(data.control.unique())]
    old = pd.read_csv(nested.read(wh.destination(case), "performance.csv"))
    sample = store.merge(data, on="variant").merge(
        old, on=["algo", "begin"], suffixes=("", "_ref"), validate="one_to_one"
    )
    require(
        len(store) == len(sample)
        and all(
            np.allclose(sample[k], sample[k + "_ref"], rtol=1.0e-10, atol=1.0e-10)
            for k in bank.DAILY
        ),
        "原账户指标变化",
    )
    files = {
        "cases.parquet": data,
        "details.parquet": stats,
        "legs.csv": y.labels,
        "gates.csv": y.gatespec,
        "market.csv": z.names,
    }
    for name, frame in files.items():
        table(root / name, frame)
    np.savez_compressed(
        root / "choices.npz",
        index=y.index,
        p=y.prices[0],
        s=y.prices[1],
        day=z.days,
        states=y.gates,
    )
    dump(
        root / "audit.json",
        dict(
            case=case,
            stage=stage,
            tests=len(stats),
            reference=checks,
            executed=int(stats.changed.gt(0).sum()),
            engine=digest(__file__),
            axes=digest(wa.__file__),
            files={k: digest(root / k) for k in [*files, "choices.npz"]},
        ),
    )
    print(case, stage, len(stats), checks, round(perf_counter() - now, 2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=dc.PRIMARY)
    parser.add_argument("stage", nargs="+", choices=["past", "recent"])
    values = parser.parse_args()
    init()
    for stage in values.stage:
        run(values.case, stage)


if __name__ == "__main__":
    main()
