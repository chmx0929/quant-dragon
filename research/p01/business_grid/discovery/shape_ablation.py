"""移除对照。仅对正式公布的每个选参办法的第一名做逐项重放。"""

from time import perf_counter
import numpy as np
from numba import njit, prange
import pandas as pd
from . import (
    bank,
    catalog_source as cs,
    nested,
    recipes,
    relearn as rl,
    shape_book as sb,
    shape_votes as sv,
    rank_train as tr,
)
from .common import init, table, digest, dump
from ..settings import require

DIR = sb.BASE / "deletion"
AXES = (
    ("窗口", recipes.WINDOWS),
    ("档位", recipes.STRENGTH),
    ("个股", recipes.QUALITY),
    ("概念", recipes.THEMES),
    ("归属", cs.MODES),
    ("排序", recipes.SORT),
    ("形态", recipes.TYPES),
)


def variants():
    out = [dict(axis="原设定", number=-1, name="完整")]
    for axis, names in AXES:
        for i, name in enumerate(names):
            out.append(dict(axis=axis, number=i, name=str(name)))
    return pd.DataFrame(out).rename_axis("omit").reset_index()


def select():
    rows = pd.read_csv(nested.read(sb.DIR, "selection.csv"))
    q = rows[rows["rank"] == 1]
    key = q.drop_duplicates("index").reset_index(drop=True)
    plan = sb.summary.annotate(key.drop(columns="family"))
    variants_table = variants()
    pairs = plan.merge(variants_table, how="cross")
    allowed = np.ones(len(pairs), bool)
    for i, x in enumerate(pairs.itertuples()):
        if x.axis == "归属" and x.mode != "all":
            allowed[i] = False
        if x.axis == "排序" and x.ranking != "等票":
            allowed[i] = False
        if x.axis == "形态" and x.number not in sv.SETS[x.group]:
            allowed[i] = False
    pairs["applicable"] = allowed
    spec = np.array(
        [
            (
                sv.PANELS.index(x.mode),
                sv.SORT.index(x.ranking),
                list(sv.SETS).index(x.group),
                sv.TYPES.index(x.method),
                x.minimum,
            )
            for x in plan.itertuples()
        ],
        np.int32,
    )
    return plan, pairs, spec


@njit(cache=True, parallel=True)
def pick(tape, params, sort_order, sets):
    # 0 为基准。1~30 分别是窗口、强度、个股、概念、归属和排序选择。
    cases = np.full((len(params), 49, len(tape)), -1, np.int16)
    for t in prange(len(tape)):
        idx = np.full(len(sort_order), -1, np.int32)
        codes = np.empty(len(idx), np.int32)
        order = np.empty(len(idx), np.int32)
        n = 0
        for u in range(4):
            for i in range(41472):
                j = tape[t, u, i]
                if j >= 0 and idx[j] < 0:
                    idx[j] = n
                    codes[n] = j
                    order[n] = sort_order[j]
                    n += 1
        if n == 0:
            continue
        omitted = np.zeros((31, 18, n), np.int32)
        totals = np.zeros((31, 18), np.int32)
        for p in range(len(params)):
            m, r, g, decision, minimum = params[p]
            omitted.fill(0)
            totals.fill(0)
            for u in range(4):
                if m < 4 and u != m:
                    continue
                for i in range(r if r < 8 else 0, 41472, 8 if r < 8 else 1):
                    j = tape[t, u, i]
                    if j < 0:
                        continue
                    f = i // 2304
                    if not sets[g, f]:
                        continue
                    col = idx[j]
                    for k in (
                        0,
                        1 + (i // 768) % 3,
                        4 + (i // 256) % 3,
                        7 + (i // 64) % 4,
                        11 + (i // 8) % 8,
                        19 + u,
                        23 + i % 8,
                    ):
                        omitted[k, f, col] += 1
                        totals[k, f] += 1
            groups = np.repeat(sets[g : g + 1].copy(), 19).reshape((18, 19)).T.copy()
            for k in range(18):
                groups[k + 1, k] = False
            lead, votes = sv.elect(omitted[0], totals[0], groups, order, n)
            for b in range(19):
                if votes[b, decision] >= minimum:
                    cases[p, 0 if b == 0 else 30 + b, t] = codes[lead[b, decision]]
            for k in range(1, 31):
                if (k >= 19 and k <= 22 and m < 4) or (k >= 23 and r < 8):
                    cases[p, k, t] = cases[p, 0, t]
                    continue
                selected, evidence = sv.elect(
                    omitted[0] - omitted[k], totals[0] - totals[k], groups[:1], order, n
                )
                if evidence[0, decision] >= minimum:
                    cases[p, k, t] = codes[selected[0, decision]]
    return cases


def verify(tape, index, spec, sort_order, layer, days):
    # 独立按条件过滤后再走原始全形态表决，核对边界日及一般交易日。
    ids = np.linspace(0, len(tape) - 1, 7, dtype=int)
    r = np.arange(41472)
    forms = sv.setup()
    values = [r // 768 % 3, r // 256 % 3, r // 64 % 4, r // 8 % 8, r % 8, r // 2304]
    masks = variants()
    cases = layer.copy()
    for omit in (0, 1, 5, 8, 12, 18, 19, 22, 28, 31, 35, 48):
        row = masks.iloc[omit]
        scan = tape[ids].copy()
        if row.axis == "归属":
            scan[:, row.number, :] = -1
            mask = np.ones(len(r), bool)
        elif omit:
            axis = ["窗口", "档位", "个股", "概念", "排序", "形态"].index(row.axis)
            mask = values[axis] != row.number
        else:
            mask = np.ones(len(r), bool)
        picks, count = sv.ballots(scan, forms, sort_order, mask)
        x = sv.expand(picks, count)[index]
        for i, (m, k, _, _, _) in enumerate(spec):
            if (row.axis == "归属" and m < 4) or (row.axis == "排序" and k < 8):
                x[i] = cases[i, 0, ids]
        require(
            np.array_equal(x, cases[:, omit][:, ids]),
            "删项重放不一致 " + str(omit) + " " + str(days[ids]),
        )


def run():
    start = perf_counter()
    plan, pairs, spec = select()
    require(len(pairs) == 49 * len(plan), "形态对照数量")
    table(DIR / "choices.csv", pairs)
    prior = pd.read_parquet(nested.read(sb.DIR, "scores.parquet"))
    summaries = []
    for stage in rl.STAGES:
        t = sb.load(stage)
        src = cs.DIR / stage
        matrix = np.load(nested.read(src, "picks.npy"), mmap_mode="r")
        sorter = np.argsort(np.argsort(t.codes)).astype(np.int32)
        for v in (2, 1, 3):
            tape = np.ascontiguousarray(matrix[v - 1].transpose(2, 0, 1))
            layer = pick(tape, spec, sorter, sv.setup())
            verify(tape, plan.id.to_numpy(), spec, sorter, layer, t.days)
            del tape
            raw = layer.reshape(len(pairs), -1)
            if v == 2:
                require(np.array_equal(layer[:, 0], t.picks[plan.id]), "形态全量不同")
            price = sb.prices(t, pairs, raw, v)
            idx = np.broadcast_to(
                np.arange(len(raw), dtype=np.int16)[:, None], raw.shape
            )
            high = np.ones(idx.shape, bool)
            for case, (origin, begin, stop) in sb.summary.cross.SAMPLES.items():
                if origin != stage:
                    continue
                first = max(0, int(t.days.searchsorted(str(begin) + "0101")) - 1)
                last = int(t.days.searchsorted(str(stop) + "0101"))
                result = tr.simulate(idx, high, *price, first, last)
                data = pd.concat(
                    [
                        pairs[
                            [
                                "index",
                                "source",
                                "id",
                                "omit",
                                "applicable",
                                "axis",
                                "number",
                                "name",
                            ]
                        ],
                        bank.summarize(result),
                    ],
                    axis=1,
                ).assign(risk=v, case=case)
                if v == 2:
                    orig = data[data.omit == 0].merge(
                        prior[prior.case == case],
                        left_on="index",
                        right_on="slot",
                        validate="one_to_one",
                    )
                    require(
                        len(orig) == len(plan)
                        and all(
                            np.allclose(
                                orig[col + "_x"],
                                orig[col + "_y"],
                                atol=1e-10,
                                rtol=1e-10,
                            )
                            for col in bank.DAILY
                        ),
                        "原成绩未对齐",
                    )
                summaries.append(data)
            print(
                stage,
                v,
                len(plan),
                np.sum(layer >= 0),
                round(perf_counter() - start, 2),
                flush=True,
            )
        del matrix, t
    report = pd.concat(summaries, ignore_index=True)
    table(DIR / "metrics.parquet", report)
    chosen = report[report.applicable & (report.risk == 2) & report.omit.ne(0)]
    bounds = (
        chosen.groupby(["case", "index", "source", "axis"])
        .agg(
            tests=("omit", "size"),
            worst=("equity", "min"),
            largest=("equity", "max"),
            middle=("equity", "median"),
            loss=("dd", "max"),
            low=("win", "min"),
        )
        .reset_index()
    )
    table(DIR / "ranges.csv", bounds)
    dump(
        DIR / "audit.json",
        dict(
            profiles=len(plan),
            scenarios=len(report),
            source=digest(__file__),
            files={
                f: digest(DIR / f)
                for f in ("choices.csv", "metrics.parquet", "ranges.csv")
            },
        ),
    )


def main():
    init()
    run()


if __name__ == "__main__":
    main()
