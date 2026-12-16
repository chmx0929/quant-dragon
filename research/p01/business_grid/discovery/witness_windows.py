"""分离票数与回看期限，测每一票的条件影响及所有 16 期限子集。"""

import argparse
from time import perf_counter
from types import SimpleNamespace
import numpy as np
import pandas as pd
from . import (
    bank,
    decision_cross as dc,
    decision_set as ds,
    full_tape as ft,
    line_menu as lm,
    nested,
    tape_check as tc,
    witness_joint as wj,
    witness_fringe as wf,
    witness_history as wh,
)
from .common import init, dump, digest, table
from ..settings import require

DIR = wh.DIR / "windows"
WINDOWS = tuple(range(8, 13))
N = 16 * 2**15


def configure(z, d):
    indices = d.records[0][0]
    raw = np.stack([ft.width(z.stage, w).yesterday[indices] for w in WINDOWS])
    return raw


def tested(d, raw, skip):
    take = [k for k, v in enumerate(WINDOWS) if v != skip]
    rows, dates, flags, levels, weight = d.records[0]
    votes = np.zeros_like(levels)
    for k, t in enumerate(wj.AXES["fall"]):
        i = ((1 * 3 + 1) * 3 + k) * 2
        votes[:, i] = np.sum(raw[take] < t, axis=0)
    return SimpleNamespace(
        **{**vars(d), "records": [(rows, dates, flags, votes, weight), d.records[1]]}
    )


def fixed(z, d, a, need, block=4096):
    x = a.copy()
    x[:, 0:2] = 1
    x[:, 2] = need - 2
    saved = []
    total = 0
    for k in range(0, len(x), block):
        y = wj.trial(z, d, x[k : k + block], "independent")
        f, checks = wf.evaluate(z, y)
        f = f[f.variant > 0].copy()
        f["variant"] += k - 1
        total += checks
        saved.append(f)
    return pd.concat(saved, ignore_index=True), total


def exclusions(case, stage, quick=False):
    tic = perf_counter()
    z, d = wj.components(case, stage)
    raw = configure(z, d)
    x = wj.offsets(8 if quick else 16)
    for skip in (0, *WINDOWS):
        other = tested(d, raw, skip)
        for need in (3,) if skip == 0 else (2, 3):
            stats, checks = fixed(z, other, x, need)
            if skip == 0 and not quick:
                ref = wj.DIR / case / stage / "exact"
                y = pd.read_parquet(nested.read(ref, "paths.parquet"))
                require(stats.equals(y), "不删期限的控制样本重算不同")
            if not quick:
                folder = DIR / case / stage / f"skip{skip}_{need}"
                table(folder / "data.parquet", stats)
                dump(
                    folder / "audit.json",
                    dict(
                        case=case,
                        stage=stage,
                        skip=skip,
                        need=need,
                        tests=len(stats),
                        checks=checks,
                        engine=digest(__file__),
                        files={"data.parquet": digest(folder / "data.parquet")},
                    ),
                )
            print(
                stage,
                skip,
                need,
                len(stats),
                checks,
                round(perf_counter() - tic, 2),
                flush=True,
            )


def subsets():
    masks = np.arange(1, 1 << 16, dtype=np.int32)
    sizes = np.fromiter((int(v).bit_count() for v in masks), dtype=np.int32)
    index = np.repeat(masks, sizes)
    count = np.repeat(sizes, sizes)
    need = (
        np.arange(len(index), dtype=np.int32)
        - np.repeat(sizes.cumsum() - sizes, sizes)
        + 1
    )
    matrix = np.stack([(index & (1 << k)) > 0 for k in range(16)]).T
    definition = pd.DataFrame(
        dict(
            mask=index,
            size=count.astype(np.int8),
            need=need.astype(np.int8),
            sum_days=(matrix @ np.arange(5, 21)).astype(np.int16),
            contains10=matrix[:, 5],
            majority=(need == count // 2 + 1),
            center=matrix[:, 3:8].sum(axis=1).astype(np.int8),
            shortest=(5 + matrix.argmax(axis=1)).astype(np.int8),
            longest=(20 - matrix[:, ::-1].argmax(axis=1)).astype(np.int8),
        )
    )
    require(
        len(definition) == N
        and (need > 0).all()
        and (need <= count).all()
        and (definition.majority.sum() == len(masks)),
        "未覆盖全部子集或票数",
    )
    return definition.rename_axis("variant").reset_index()


def construct(b, active):
    z = b.z
    item = b.methods.set_index("algo").loc[wj.FOCUS]
    select = z.allowed[1] & z.verdict[1] & active & z.market[33][z.daysnum]
    index = np.flatnonzero(select & (z.flags[1] > 0)).astype(np.int32)
    data = index, z.daysnum[index], z.flags[1, index], z.scores[1, index]
    original = b.pos.ids[[item.yes, item.no]]
    return original, data


def options(z, approved, original, data, subset):
    result = lm.choose(
        *data,
        subset["mask"].to_numpy(np.int32),
        subset.need.to_numpy(np.int32),
        len(z.days),
    )
    ids = np.vstack([original, result])
    cap = np.full(len(ids), 3, np.int32)
    cap[1] = 0
    exit_id = np.where(cap == 3, 245, 183)
    p, s = tc.fills(z, ids, approved, cap, exit_id)
    side = np.arange(1, len(ids), dtype=np.int32)
    side[0] = 0
    y = SimpleNamespace(
        prices=(p, s, z.opening, z.mark),
        gates=z.switches,
        cases=pd.DataFrame(dict(yes=side, no=1, state=2, control=0)),
    )
    return y


def compare(case, stage, data, meta):
    directory = wf.DIR / case / stage
    choices = pd.read_parquet(
        nested.read(directory, "cases.parquet"), filters=[("algo", "==", wj.FOCUS)]
    )
    old = pd.read_parquet(nested.read(directory, "details.parquet"))
    lines = lm.windows()
    values = choices[choices.group.eq("width") & choices.leg.eq("yes")].copy()
    values = pd.concat([values, choices[choices.group.eq("center")].assign(value=673)])
    match = values[["variant", "value"]].merge(
        lines, left_on="value", right_on="line", validate="one_to_one"
    )
    matched = (
        match[["variant", "mask", "need"]]
        .rename(columns={"variant": "alt"})
        .merge(meta, on=["mask", "need"], validate="one_to_one")
    )
    original = old.rename(columns={"variant": "alt"}).merge(
        matched[["alt", "variant"]], on="alt"
    )
    joint = original.merge(
        data,
        on=["variant", "period", "begin"],
        suffixes=("_ref", ""),
        validate="one_to_one",
    )
    require(
        len(match) == len(matched) == len(lines)
        and len(joint) == len(original)
        and all(
            np.allclose(joint[k], joint[k + "_ref"], rtol=1.0e-10, atol=1.0e-10)
            for k in bank.DAILY
        ),
        "子集与原连续窗口有异",
    )
    return len(joint)


def powerset(case, stage, quick=False):
    now = perf_counter()
    b = wh.read(case, stage)
    z = b.z
    active, approved = (
        ds.available(z, 2) if case == "base" else ds.evidence(z, dc.PRIMARY[case])
    )
    original, data = construct(b, active)
    meta = subsets()
    if quick:
        meta = meta.iloc[:8192]
    results = []
    checks = 0
    for i in range(0, len(meta), 8192):
        y = options(z, approved, original, data, meta.iloc[i : i + 8192])
        d, verified = wf.evaluate(z, y)
        d = d[d.variant.gt(0)].copy()
        d["variant"] += i - 1
        checks += verified
        results.append(d)
        if i % 65536 == 0:
            print(
                stage, i, len(meta), checks, round(perf_counter() - now, 2), flush=True
            )
    if quick:
        return
    stats = pd.concat(results, ignore_index=True)
    verified = compare(case, stage, stats, meta)
    destination = DIR / case / stage / "subsets"
    table(destination / "windows.parquet", meta)
    table(destination / "data.parquet", stats)
    dump(
        destination / "audit.json",
        dict(
            case=case,
            stage=stage,
            trials=len(stats),
            fits=checks,
            common=verified,
            engine=digest(__file__),
            files={
                k: digest(destination / k) for k in ["data.parquet", "windows.parquet"]
            },
        ),
    )
    print(
        case,
        stage,
        len(meta),
        len(stats),
        verified,
        checks,
        round(perf_counter() - now, 2),
        flush=True,
    )


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("case", choices=dc.PRIMARY)
    cli.add_argument("stage", choices=["past", "recent"])
    cli.add_argument("mode", choices=["powerset", "drop"])
    cli.add_argument("--quick", action="store_true")
    args = cli.parse_args()
    init()
    (powerset if args.mode == "powerset" else exclusions)(
        args.case, args.stage, args.quick
    )


if __name__ == "__main__":
    main()
