"""两侧可交易组合的历史锁定、年度重启、逐笔复算和权重敏感性。"""

from time import perf_counter
import numpy as np
import pandas as pd
from . import (
    bank,
    pair_cross as pc,
    rank_changes as rc,
    rank_train as tr,
    signal_history as sh,
    utility,
)
from .common import init, table, dump, digest
from ..settings import require

DIR = pc.DIR / "selection"
N = pc.N
K = pc.K
KEEP = ("all", "separate", "with14", "other14", "anchor", "with86", "one", "cash")
PRESET = (9, 14, 259)
CUTOFF = -1.0e7
KEY = ["state", "yes", "no"]


def subsets(book):
    a, b = np.indices((N, N), dtype=np.int32)
    names = np.r_[pd.factorize(book.setup, sort=True)[0], -1]
    both = (a < N - 1) & (b < N - 1)
    different = both & (names[a] != names[b])
    contain = (a == 14) | (b == 14)
    return dict(
        zip(
            KEEP,
            [
                np.ones_like(a, bool),
                different,
                contain,
                different & contain,
                ((a == 14) & (b == 259)) | ((b == 14) & (a == 259)),
                (a == 86) | (b == 86),
                (a == b) & both,
                (a == N - 1) ^ (b == N - 1),
            ],
            strict=True,
        )
    )


def scores(arr):
    n = arr["n"].astype(float)
    w = arr["w"].astype(float)
    eq = arr["equity"]
    d = arr["dd"]
    joint = (
        np.log2(np.maximum(eq, 1.0e-150)) + 10.0 * (w - 0.5 * n) / (n + 20.0) - 10.0 * d
    )
    joint[(n <= 0) | (eq <= 0)] = -1.0e8
    return joint


def estimates(v):
    ok = (v > CUTOFF).all(axis=(0, 1))
    mid = v[1]
    avg = np.where(ok, v.mean((0, 1)), -1.0e8)
    return {
        "joint": avg,
        "middle": np.where((mid > CUTOFF).all(0), mid.mean(0), -1.0e8),
        "earliest": mid[0],
        "low": v.min((0, 1)),
        "weak": mid.min(0),
    }


def best(book, targets):
    masks = subsets(book)
    where = {key: np.flatnonzero(raw) for key, raw in masks.items()}
    rows = []
    details = []
    distribution = []
    tic = perf_counter()
    for state in range(K):
        for sample in pc.SAMPLES:
            data = np.stack([pc.read(sample, risk, state) for risk in (1, 2, 3)])
            v = scores(data)
            d = estimates(v)
            if sample == "recent":
                q = data[1, 0]
                g = np.log2(np.maximum(q["equity"], 1.0e-150))
                wins = 10 * (q["w"] - q["n"] * 0.5) / (q["n"] + 20.0)
                d["gain"] = np.where(v[1, 0] > CUTOFF, v[1, 0] + g, -1.0e8)
                d["wins"] = np.where(v[1, 0] > CUTOFF, v[1, 0] + wins, -1.0e8)
                d["draw"] = np.where(v[1, 0] > CUTOFF, v[1, 0] - 10 * q["dd"], -1.0e8)
                d["period_low"] = (v[1] - targets[:, None, None]).min(0)
                d["period_mean"] = np.where(
                    (v[1] > CUTOFF).all(0),
                    (v[1] - targets[:, None, None]).mean(0),
                    -1e8,
                )
                for group, mask in masks.items():
                    superior = v[1] > targets[:, None, None]
                    distribution.append(
                        dict(
                            state=state,
                            group=group,
                            total=int(mask.sum()),
                            n20=int(((q["n"] >= 20) & mask).sum()),
                            ahead=int((superior[0] & mask).sum()),
                            n20_ahead=int((superior[0] & mask & (q["n"] >= 20)).sum()),
                            all5=int((superior.all(0) & mask).sum()),
                            all5_n20=int(
                                (superior.all(0) & mask & (q["n"] >= 20)).sum()
                            ),
                            allrisk=int(
                                (
                                    (v > targets[None, :, None, None]).all((0, 1))
                                    & mask
                                ).sum()
                            ),
                        )
                    )
            for label, metric in d.items():
                val = metric.ravel().round(10)
                for group, ix in where.items():
                    index = ix[np.argmax(val[ix])]
                    if val[index] <= CUTOFF:
                        continue
                    a, b = divmod(int(index), N)
                    rows.append(
                        dict(
                            state=state,
                            yes=a,
                            no=b,
                            sample=sample,
                            criterion=label,
                            group=group,
                            score=val[index],
                        )
                    )
            if sample == "recent":
                aa, bb = np.nonzero((v[1] > targets[:, None, None]).all(0))
                if len(aa):
                    details.append(
                        pd.DataFrame(
                            dict(
                                state=state,
                                yes=aa,
                                no=bb,
                                edge_min=d["period_low"][aa, bb],
                                edge_mean=d["period_mean"][aa, bb],
                                n=q["n"][aa, bb],
                                w=q["w"][aa, bb],
                                equity=q["equity"][aa, bb],
                                dd=q["dd"][aa, bb],
                                allrisk=(v[:, :, aa, bb] > targets[None, :, None]).all(
                                    (0, 1)
                                ),
                            )
                        )
                    )
        print(state, round(perf_counter() - tic, 1), flush=True)
    ranks = pd.DataFrame(rows).sort_values(
        ["sample", "group", "criterion", "score", *KEY],
        ascending=[True, True, True, False, True, True, True],
    )
    ranks["rank"] = 1 + ranks.groupby(["sample", "criterion", "group"]).cumcount()
    table(DIR / "ranks.csv", ranks)
    counts = pd.DataFrame(distribution)
    require(counts.loc[counts.group == "all", "total"].sum() == N * N * K, "少算配对")
    table(DIR / "counts.csv", counts)
    if details:
        table(DIR / "across.parquet", pd.concat(details, ignore_index=True))
    return ranks[ranks["rank"].eq(1)].copy()


def plans(selected):
    cases = [PRESET, (9, 259, 14), (0, 14, 14), (0, 259, 259), (0, 86, 86)]
    base = (
        pd.concat([pd.DataFrame(cases, columns=KEY), selected[KEY]], ignore_index=True)
        .drop_duplicates()
        .reset_index(drop=True)
    )
    controls = pd.concat(
        [base.assign(no=base.yes, state=0), base.assign(yes=base.no, state=0)],
        ignore_index=True,
    )
    ids = (
        pd.concat([base, controls], ignore_index=True)
        .drop_duplicates()
        .reset_index(drop=True)
    )
    ids = ids[~((ids.yes == N - 1) & (ids.no == N - 1))].reset_index(drop=True)
    ids = ids.rename_axis("id").reset_index()
    left = ids[ids.state == 0]
    yes = left[left.yes == left.no].set_index("yes").id
    ids["only_yes"] = ids.yes.map(yes).fillna(-1).astype(int)
    ids["only_no"] = ids.no.map(yes).fillna(-1).astype(int)
    ids["check"] = ids.id < len(base)
    return ids


def analyze(z, sample, ids):
    checks = 0
    out = []
    log = []
    starts, stop = pc.period(z, sample)
    years = pc.SAMPLES[sample][1]
    for delay in [0, 1]:
        tested = ids if delay == 0 else ids[ids.check]
        path = np.stack(
            [
                pc.route(z.view[2][:, s.state], s.yes, s.no, delay)
                for s in tested.itertuples()
            ]
        )
        high = np.ones_like(path, bool)
        for risk in (1, 2, 3):
            money = pc.one_leg(z, risk)
            if delay == 0:
                exact = np.empty((len(years), len(ids)), pc.DTYPE)
                for state, group in tested.groupby("state"):
                    a = pc.read(sample, risk, state)
                    exact[:, group.id.to_numpy()] = a[
                        :, group.yes.to_numpy(), group.no.to_numpy()
                    ]
            for index, (year, first) in enumerate(zip(years, starts, strict=True)):
                history = tr.simulate(path, high, *money, first, stop)
                current = bank.summarize(history)
                units = current[list(pc.DTYPE.names)].to_numpy(float)
                if delay == 0:
                    ref = np.column_stack([exact[index][k] for k in pc.DTYPE.names])
                    require(
                        np.allclose(units, ref, atol=1e-10, rtol=1e-10),
                        "重启与整段不吻合",
                    )
                    checks += len(ids)
                out.append(
                    current.assign(
                        id=tested.id.to_numpy(),
                        sample=sample,
                        begin=year,
                        delay=delay,
                        risk=risk,
                    )
                )
                if (
                    risk == 2
                    and delay == 0
                    and (index == 0 or (sample == "recent" and year == 2025))
                ):
                    for j, i in enumerate(tested.id):
                        if units[j, 2] <= 0:
                            continue
                        orders = rc.recheck(
                            path[j],
                            high[j],
                            money,
                            first,
                            z.days[:stop],
                            z.codes,
                            units[j],
                        )
                        for event in orders:
                            day = z.days.searchsorted(event["signal"])
                            flag = z.view[2][day, ids.state.iat[i]]
                            event.update(
                                id=i, sample=sample, begin=year, truth=bool(flag)
                            )
                            require(
                                event["expert"]
                                == int(ids.yes.iat[i] if flag else ids.no.iat[i]),
                                "配对时钟不符",
                            )
                            if event["entry"]:
                                require(
                                    event["entry"] > event["signal"]
                                    and (
                                        not event["exit"]
                                        or event["exit"] > event["entry"]
                                    ),
                                    "T+1 交易次序有误",
                                )
                            log.append(event)
    return pd.concat(out, ignore_index=True), pd.DataFrame(log), checks


def main():
    init()
    past = sh.original(True)
    online = pd.read_csv(pc.rl.guarded.DIR / "fixed/controls.csv")
    target = (
        utility.annotate(online[online.algo.eq("online")])
        .set_index("begin")
        .loc[list(pc.SAMPLES["recent"][1]), "combined"]
        .to_numpy()
    )
    selected = best(past.book, target)
    ids = plans(selected)
    ids["name"] = np.array(past.view[1])[ids.state]
    require(ids.iloc[0]["name"] == "涨跌停比至少二", "预选条件变化")
    selection = selected.merge(ids, validate="many_to_one")
    require(len(selection) == len(selected), "交叉表索引失败")
    table(DIR / "ids.csv", ids)
    table(DIR / "selected.csv", selection)
    a = analyze(past, "past", ids)
    del past
    recent = sh.original(False)
    b = analyze(recent, "formation", ids)
    c = analyze(recent, "recent", ids)
    complete = pd.concat([q[0] for q in (a, b, c)], ignore_index=True)
    deals = pd.concat([q[1] for q in (a, b, c)], ignore_index=True)
    table(DIR / "reports.parquet", complete)
    table(DIR / "orders.parquet", deals)
    reference = complete[
        (complete.delay == 0) & (complete.risk == 2) & complete["sample"].eq("recent")
    ]
    profiles = []
    for col, group in selection.groupby("sample"):
        year = 2025 if col == "formation" else 2022
        profiles.append(
            group.merge(
                reference[reference.begin.eq(year)].drop(columns="sample"),
                on="id",
                validate="many_to_one",
            )
        )
    results = pd.concat(profiles, ignore_index=True)
    table(DIR / "transfer.csv", results)
    dump(
        DIR / "audit.json",
        dict(
            paths=len(complete),
            checks=sum(q[2] for q in (a, b, c)),
            orders=len(deals),
            source=digest(__file__),
            inputs={k: digest(pc.DIR / "all" / k / "audit.json") for k in pc.SAMPLES},
            files={
                p.name: digest(p)
                for p in DIR.iterdir()
                if p.suffix in (".parquet", ".csv")
            },
        ),
    )
    print(
        results[
            results.group.eq("all") & results.criterion.isin(["joint", "earliest"])
        ][
            [
                "sample",
                "criterion",
                "yes",
                "no",
                "name",
                "begin",
                "n",
                "w",
                "equity",
                "dd",
                "combined",
            ]
        ]
        .round(3)
        .to_string(index=False),
        flush=True,
    )


if __name__ == "__main__":
    main()
