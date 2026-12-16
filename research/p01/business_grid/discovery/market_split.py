"""逐日开关复核，及市场变化对观察、名次、强弱和交易资格的独立影响。"""

import argparse
from hashlib import sha256
from itertools import product
from time import perf_counter
import json

import numpy as np
import pandas as pd

from . import (
    bank,
    ballot_pool as bp,
    catalog_speed as fast,
    market_grid as mg,
    nested,
    rank_train as tr,
    rank_changes as rc,
    relearn as rl,
)
from .common import init, table, dump, digest
from ..settings import require

DIR = mg.DIR / "influence"
AXES = ("rank", "gate", "second", "full", "trade")
TESTS = np.array(list(product((0, 1), repeat=len(AXES))), dtype=np.int32)


def load():
    a, b = mg.data(True), mg.data(False)
    days = pd.concat([a[1], b[1]], ignore_index=True)
    source = pd.read_csv(nested.read(mg.DIR, "periods.csv"), dtype={"day": str})
    require(
        np.array_equal(days.day, source.day)
        and np.array_equal(days.score, source.score)
        and np.array_equal(days["count"], source["count"]),
        "大盘历史变化",
    )
    hot = days.score.to_numpy()
    amount = days["count"].to_numpy()
    standard = (hot >= 50) & (amount >= 80)
    change = (hot >= 49) & (amount >= 79) & ((hot <= 50) | (amount <= 80))
    return a, b, days, standard, change


def split(a, b, active):
    n = len(a[0].days)
    return mg.market(a, active[:n]), mg.market(b, active[n:])


def flip():
    start = perf_counter()
    a, b, days, base, change = load()
    results = []
    signals = []
    examples = []
    old = pd.read_csv(
        nested.read(rl.DIR / "control", "polls.csv"), dtype={"update": str}
    )
    for k in rl.STAGES:
        with np.load(nested.read(rl.DIR / "control", k + ".npz")) as f:
            original = f["routes"]
        examples.append(original[rl.PROFILES.index("b_r1104")])
    for i, t in enumerate(np.flatnonzero(change)):
        day = days.day.iat[t]
        mask = base.copy()
        mask[t] = not mask[t]
        target = DIR / "day" / day
        left, right = split(a, b, mask)
        if (target / "audit.json").exists():
            scores = pd.read_csv(nested.read(target, "scores.csv"))
        else:
            with fast.faster():
                scores, _ = rl.replay(left, right, target)
        votes = pd.read_csv(nested.read(target, "polls.csv"), dtype={"update": str})
        require(np.array_equal(votes["update"], old["update"]), "投票日期有误")
        turn = (votes.second != old.second) | (votes.full != old.full)
        require((votes.loc[turn, "update"] >= day).all(), "当天市场改变过去的选择")
        delta = []
        affected = []
        for src, original, k in zip((left, right), examples, rl.STAGES, strict=True):
            with np.load(nested.read(target, k + ".npz")) as f:
                route = f["routes"][rl.PROFILES.index("b_r1104")]
            varied = src.days[original != route]
            require((varied >= day).all(), "触发日期有误")
            affected.extend(varied)
            if day in src.days:
                j = int(np.searchsorted(src.days, day))
                p, s = (
                    src.prices[:2]
                    if mask[t]
                    else (a if k == "past" else b)[0].prices[:2]
                )
                gated = (s[:, j] >= 0) & src.book.template.isin((3, 6)).to_numpy()
                for h in np.flatnonzero(gated):
                    delta.append(
                        dict(
                            day=day,
                            added=bool(mask[t]),
                            expert=h,
                            code=src.codes[p[h, j]],
                            entry=src.days[j + 1],
                            sold=src.days[s[h, j]] if s[h, j] < len(src.days) else "",
                        )
                    )
        info = dict(
            day=day,
            score=int(days.score.iat[t]),
            limit=int(days["count"].iat[t]),
            added=bool(mask[t]),
            proposals=len(delta),
            stocks=len({v["code"] for v in delta}),
            switches=int(turn.sum()),
            first_switch=votes.loc[turn, "update"].min() if turn.any() else "",
            routes=len(affected),
            first_route=min(affected, default=""),
        )
        scores = scores.assign(**info)
        results.append(scores)
        signals.extend(delta)
        print(
            i + 1, int(change.sum()), info, round(perf_counter() - start, 1), flush=True
        )
    table(DIR / "day/results.csv", pd.concat(results, ignore_index=True))
    table(DIR / "day/signals.csv", pd.DataFrame(signals))
    dump(
        DIR / "day/audit.json",
        dict(
            count=int(change.sum()),
            code=digest(__file__),
            files={k: digest(DIR / "day" / k) for k in ["results.csv", "signals.csv"]},
        ),
    )


def time_states(base, vary):
    require(np.array_equal(base["update"], vary["update"]), "日期错位")
    pools = (base, vary)
    return np.array(
        [
            [pools[side].second, pools[weight].full]
            for side, weight in product((0, 1), repeat=2)
        ],
        bool,
    )


def learn(left, right):
    with fast.faster():
        a = rl.schedule(left)
        b = rl.schedule(right, left)
    return a, b


def contribution(diff):
    from math import factorial

    n = len(AXES)
    all_delta = []
    for j, k in enumerate(AXES):
        ids = np.flatnonzero(TESTS[:, j] == 0)
        bigger = ids + 2 ** (n - 1 - j)
        cols = TESTS[ids].sum(1)
        weights = np.array(
            [factorial(int(i)) * factorial(int(n - i - 1)) / factorial(n) for i in cols]
        )
        value = np.tensordot(weights, diff[bigger] - diff[ids], axes=(0, 0))
        all_delta.append(value)
    values = np.stack(all_delta)
    require(
        np.allclose(values.sum(0), diff[-1] - diff[0], atol=1e-10, rtol=1e-10),
        "加总不符",
    )
    return values


def measure(early, src, trained, observed, target):
    clocks = time_states(*observed)
    events = []
    combinations = []
    labels = []
    choices = []
    positions = []
    for r, g in product((0, 1), repeat=2):
        order = trained[r][0]
        flags = trained[g][1]
        ten = bp.paths(src[0], order, flags, early)
        routes, high = bp.apply(ten, clocks, src[0].days)
        coordinates = np.array([[r, g, y, z] for y, z in product((0, 1), repeat=2)])
        combinations.append(np.repeat(coordinates, len(rl.PROFILES), axis=0))
        labels.extend(rl.PROFILES * 4)
        choices.append(routes)
        positions.append(high)
    plan = np.vstack(choices)
    high = np.vstack(positions)
    attrs = pd.DataFrame(np.vstack(combinations), columns=AXES[:-1]).assign(algo=labels)
    require(len(plan) == len(rl.PROFILES) * 16, "遗漏市场拆分")
    scores = []
    for u, view in enumerate(src):
        row = attrs.assign(trade=u)
        for year in range(2018, 2022) if early else range(2022, 2027):
            first = max(0, int(view.days.searchsorted(str(year) + "0101")) - 1)
            state = tr.simulate(plan, high, *view.prices, first, len(view.days))
            values = bank.summarize(state)
            scores.append(pd.concat([row, values], axis=1).assign(begin=year))
            if year in (2018, 2022):
                for idx in np.flatnonzero(row.algo.eq("b_r1104")):
                    receipt = rc.recheck(
                        plan[idx],
                        high[idx],
                        view.prices,
                        first,
                        view.days,
                        view.codes,
                        values.loc[idx, bank.DAILY].to_numpy(float),
                    )
                    if receipt:
                        events.append(
                            pd.DataFrame(receipt).assign(
                                **row.iloc[idx].to_dict(), begin=year
                            )
                        )
    records = (
        pd.concat(scores, ignore_index=True)
        .sort_values([*AXES, "algo", "begin"])
        .reset_index(drop=True)
    )
    pure = records[records[list(AXES)].nunique(axis=1) == 1]
    report = pure.merge(
        target,
        left_on=["algo", "begin", "trade"],
        right_on=["algo", "begin", "condition"],
        validate="one_to_one",
    )
    require(
        len(report) == len(pure)
        and all(
            np.allclose(report[q + "_x"], report[q + "_y"], atol=1e-10, rtol=1e-10)
            for q in bank.DAILY
        ),
        "两端未复现",
    )
    fixed = records[(records[list(AXES[:-1])].sum(axis=1) == 0) & records.trade.eq(1)]
    require(len(fixed) > 0, "缺少外部市场对照")
    fieldnames = ["combined", "log2", "win_term", "draw_term"]
    parts = records.assign(
        log2=np.log2(records.equity),
        win_term=10 * (records.w - records.n * 0.5) / (records.n + 20),
        draw_term=-10 * records.dd,
    )
    # 选参用的无平仓惩罚值不能进入加法归因。无平仓时胜率贡献为零，
    # 仍按每日收盘权益与真实回撤计算。原排名数据不变。
    require((records.equity > 0).all(), "净值归零，不能对数归因")
    valid = records.n.gt(0)
    parts["combined"] = parts.log2 + parts.win_term + parts.draw_term
    require(
        np.allclose(
            parts.loc[valid, "combined"],
            records.loc[valid, "combined"],
            rtol=1e-10,
            atol=1e-10,
        ),
        "有效账户综合分变化",
    )
    dif = parts[fieldnames].to_numpy().reshape(len(TESTS), -1, len(fieldnames))
    marginal = contribution(dif)
    raw = parts.iloc[: dif.shape[1]][["algo", "begin"]].reset_index(drop=True)
    raw["empty_paths"] = (~valid).to_numpy().reshape(len(TESTS), -1).sum(0)
    outcome = pd.concat(
        [
            pd.concat([raw, pd.DataFrame(v, columns=fieldnames)], axis=1).assign(
                axis=name
            )
            for name, v in zip(AXES, marginal, strict=True)
        ],
        ignore_index=True,
    )
    return records, pd.concat(events, ignore_index=True), outcome


def full(test):
    clock = perf_counter()
    a, b, days, _, _ = load()
    settings = pd.read_csv(nested.read(mg.DIR, "definition.csv"))
    periods = days[["score", "count"]]
    summary = pd.read_csv(nested.read(mg.DIR, "summary.csv"))
    basis = summary[summary.study.eq("base") & summary.adaptive].copy()
    selected = summary[summary.adaptive].drop_duplicates(["key", "algo", "begin"])
    original = learn(a[0], b[0])
    baseline = bp.read(rl.DIR / "control")
    targets = {}
    for tag, x, y, shift, v in mg.masks(
        periods.score.to_numpy(), periods["count"].to_numpy()
    ):
        key = sha256(v.tobytes()).hexdigest()[:20]
        targets[key] = v
    require(set(targets) == set(settings.key), "大盘列表不一致")
    keys = list(targets)
    subset = (
        settings[
            settings.study.eq("grid")
            & (settings.hot.sub(50).abs() <= 1)
            & (settings.limit.sub(80).abs() <= 1)
        ]
        .key.unique()
        .tolist()
    )
    keys = list(dict.fromkeys([keys[0], *subset, *keys]))
    metrics = []
    contributions = []
    signals = []
    for i, key in enumerate(keys):
        if test and i >= test:
            break
        folder = DIR / "decomposition" / key
        if not (folder / "audit.json").exists():
            left, right = split(a, b, targets[key])
            obs = bp.read(mg.DIR / key / "paths")
            grades = learn(left, right)
            comparison = pd.concat(
                [
                    basis.assign(condition=0),
                    selected[selected.key == key].assign(condition=1),
                ]
            )
            summary_rows = []
            log = []
            effects = []
            for j, src in enumerate(((a[0], left), (b[0], right))):
                out, trades, terms = measure(
                    j == 0, src, (original[j], grades[j]), (baseline, obs), comparison
                )
                summary_rows.append(out)
                log.append(trades)
                effects.append(terms)
            for name, values in [
                ("scores", summary_rows),
                ("ledger", log),
                ("effects", effects),
            ]:
                table(
                    folder / (name + ".parquet"), pd.concat(values, ignore_index=True)
                )
            dump(
                folder / "audit.json",
                dict(
                    code=digest(__file__),
                    key=key,
                    files={
                        name: digest(folder / name)
                        for name in (
                            "scores.parquet",
                            "ledger.parquet",
                            "effects.parquet",
                        )
                    },
                ),
            )
        else:
            require(
                json.loads((folder / "audit.json").read_bytes())["code"]
                == digest(__file__),
                "拆分程序变化",
            )
        metrics.append(
            pd.read_parquet(nested.read(folder, "scores.parquet")).assign(key=key)
        )
        contributions.append(
            pd.read_parquet(nested.read(folder, "effects.parquet")).assign(key=key)
        )
        if key in subset:
            signals.append(
                pd.read_parquet(nested.read(folder, "ledger.parquet")).assign(key=key)
            )
        print(i + 1, len(keys), key, round(perf_counter() - clock, 2), flush=True)
    if test:
        return
    report = pd.concat(metrics, ignore_index=True)
    fixed = report[(report[list(AXES[:-1])].sum(axis=1) == 0) & report.trade.eq(1)]
    reference = summary[~summary.adaptive].drop_duplicates(["key", "algo", "begin"])
    matched = reference.merge(fixed, on=["key", "algo", "begin"], validate="one_to_one")
    require(
        len(matched) == len(reference)
        and all(
            np.allclose(matched[k + "_x"], matched[k + "_y"], rtol=1e-10, atol=1e-10)
            for k in bank.DAILY
        ),
        "只改交易层时不一致",
    )
    table(DIR / "scores.parquet", report)
    table(DIR / "effects.parquet", pd.concat(contributions, ignore_index=True))
    table(DIR / "nearby.parquet", pd.concat(signals, ignore_index=True))
    dump(
        DIR / "audit.json",
        dict(
            keys=len(keys),
            records=len(report),
            source=digest(__file__),
            files={
                k: digest(DIR / k)
                for k in ["scores.parquet", "effects.parquet", "nearby.parquet"]
            },
        ),
    )


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("task", choices=["flip", "full"])
    cli.add_argument("--test", type=int, default=0)
    args = cli.parse_args()
    init()
    flip() if args.task == "flip" else full(args.test)


if __name__ == "__main__":
    main()
