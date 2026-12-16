"""两模板的交易和月末切换全部重新生成，另测固定行情判断。"""

import json
import argparse
from hashlib import sha256
from time import perf_counter

import numpy as np
import pandas as pd

from . import (
    ballot_pool as bp,
    catalog_drop as cd,
    catalog_speed as speed,
    lookback_grid as lk,
    market_grid as mg,
    nested,
    public_state as pub,
    relearn as rl,
)
from .common import init, table, dump, digest
from ..settings import require

DIR = rl.DIR / "compact"
WATCH = (4994, 40827, 23205, 4992, 36567, 0, 4989, 37890, 16778, 36579, 36570)
PROFILE = rl.PROFILES


def reduced(src):
    use = np.flatnonzero(src.book.template.isin((3, 6)))
    require(len(use) == 144, "缩减策略数量不对")
    return cd.apply(src, use)


def anchor():
    root = cd.DIR
    q = pd.read_csv(nested.read(root, "items.csv"))
    rows = q[q.dimension.eq("only") & q.label.eq("3+6")]
    require(len(rows) == 1, "未找到144条参照")
    return root / rows.key.iat[0][:16]


def climates():
    base = bp.read(anchor())
    root = pub.DIR / "population"
    policies = pd.read_csv(nested.read(root, "policies.csv"))
    plans = policies[
        policies.id.isin(WATCH) | policies.method.isin(("control", "first", "second"))
    ].copy()
    with np.load(nested.read(root, "switches.npz")) as f:
        require(np.array_equal(base["update"], f["updates"]), "行情时点不一致")
        keys = f["keys"][plans.path]
    labels = [
        "PC" + str(x.id) if x.id in WATCH else x.method for x in plans.itertuples()
    ]
    labels.insert(0, "compact")
    labels.extend(["first_full", "second_full", "first_half", "second_half"])
    keys = np.concatenate(
        [
            base[["second", "full"]].to_numpy().T[None, :, :],
            keys,
            np.repeat(
                np.array([[False, True], [True, True], [False, False], [True, False]])[
                    :, :, None
                ],
                len(base),
                axis=2,
            ),
        ]
    )
    require(len(keys) == len(labels) and len(labels) == len(WATCH) + 8, "切换规则缺失")
    return np.array(labels), keys


def replay(old, cur, early):
    first = max(0, int(cur.days.searchsorted("20180101")) - 1) if early else 0
    with speed.faster():
        order, flags = rl.schedule(cur, old)
    tensor = bp.paths(cur, order, flags, early)
    return (cur, order, flags, first), tensor


def calculate(old, cur, root, first=False):
    a = replay(None, old, True)
    b = replay(old, cur, False)
    policy = rl.policies()
    ballot = rl.polls(policy, [a[0], b[0]])
    labels, keys = climates()
    keys = np.concatenate([ballot[["second", "full"]].to_numpy().T[None, :, :], keys])
    labels = np.concatenate((["adapt"], labels))
    require(np.array_equal(ballot["update"], bp.read(anchor())["update"]), "首日错位")
    output = []
    if first:
        require(np.array_equal(keys[0], keys[1]), "144 条原表决未复现")
    table(root / "polls.csv", ballot)
    files = ["polls.csv"]
    for early, (part, tensor) in zip((True, False), (a, b), strict=True):
        src = part[0]
        k = rl.STAGES[0 if early else 1] + ".npz"
        branches, full = bp.apply(tensor, keys[:1], src.days)
        if first:
            with np.load(nested.read(anchor(), k)) as f:
                require(
                    np.array_equal(branches, f["routes"])
                    and np.array_equal(full[0], f["high"])
                    and np.array_equal(src.days, f["days"]),
                    "144 条原路由未复现",
                )
        scores = bp.score(src, tensor, keys, early, profiles=PROFILE)
        scores["state"] = labels[scores.path]
        output.append(scores.drop(columns="path"))
        np.savez_compressed(root / k, days=src.days, tensor=tensor)
        files.append(k)
    q = pd.concat(output, ignore_index=True)
    if first:
        expected = pd.read_csv(nested.read(anchor(), "scores.csv"))
        compare = q[q.state.eq("adapt")].merge(
            expected, on=["algo", "begin"], validate="one_to_one"
        )
        require(
            len(compare) == len(PROFILE) * 9
            and all(
                np.allclose(
                    compare[k + "_x"], compare[k + "_y"], atol=1e-11, rtol=1e-11
                )
                for k in rl.bank.DAILY
            ),
            "144 条成交未复现",
        )
    table(root / "scores.parquet", q)
    files.append("scores.parquet")
    dump(
        root / "audit.json",
        dict(
            files={k: digest(root / k) for k in files},
            profiles=list(PROFILE),
            methods=len(labels),
            updates=len(ballot),
            code=digest(__file__),
        ),
    )
    return q


def instances(study):
    if study == "width":
        early, late = lk.load(True), lk.load(False)
        for i, (a, b) in enumerate(lk.variants()):
            key = f"{a}_{b}"

            def build(a=a, b=b):
                return reduced(lk.replace(early, a, b)), reduced(lk.replace(late, a, b))

            yield key, [dict(key=key, w3=a, w6=b)], build
    else:
        early, late = mg.data(True), mg.data(False)
        q = pd.concat((early[1], late[1]), ignore_index=True)
        stop = len(early[1])
        grouped = {}
        desc = {}
        for label, hot, n, d, ok in mg.masks(q.score.to_numpy(), q["count"].to_numpy()):
            key = sha256(ok.tobytes()).hexdigest()[:20]
            if key in grouped:
                require(np.array_equal(ok, grouped[key]), "大盘哈希冲突")
            grouped[key] = ok
            desc.setdefault(key, []).append(
                dict(key=key, study=label, hot=hot, limit=n, delay=d)
            )
        for i, (key, mask) in enumerate(grouped.items()):

            def build(mask=mask, initial=i == 0):
                return reduced(mg.market(early, mask[:stop], initial)), reduced(
                    mg.market(late, mask[stop:], initial)
                )

            yield key, desc[key], build


def run(study, limit):
    tic = perf_counter()
    folder = DIR / study
    spec = []
    frames = []
    for i, (key, desc, build) in enumerate(instances(study)):
        if limit and i >= limit:
            return
        root = folder / key
        if (root / "audit.json").is_file():
            require(
                json.loads((root / "audit.json").read_bytes())["code"]
                == digest(__file__),
                "程序已变化",
            )
            q = pd.read_parquet(nested.read(root, "scores.parquet"))
        else:
            past, recent = build()
            q = calculate(past, recent, root, first=i == 0)
        spec.extend(desc)
        frames.append(q.assign(key=key))
        x = (
            q[q.algo.eq("b_r1104") & q.begin.eq(2022)]
            .set_index("state")
            .loc[["adapt", "compact", "PC4994", "PC40827"]]
        )
        print(
            i + 1,
            key,
            x.equity.round(3).tolist(),
            round(perf_counter() - tic, 1),
            flush=True,
        )
    scores = pd.concat(frames, ignore_index=True)
    require(
        len(spec) == (256 if study == "width" else 245)
        and len(scores) == len(frames) * (len(WATCH) + 9) * len(PROFILE) * 9
        and not scores.duplicated(["key", "state", "algo", "begin"]).any(),
        "覆盖不完整",
    )
    table(folder / "cases.csv", pd.DataFrame(spec))
    table(folder / "scores.parquet", scores)
    dump(
        folder / "audit.json",
        dict(
            states=len(WATCH) + 9,
            inputs=len(spec),
            actual=len(scores),
            files={k: digest(folder / k) for k in ("cases.csv", "scores.parquet")},
            source=digest(__file__),
        ),
    )


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("study", choices=("width", "market"))
    cli.add_argument("--limit", type=int)
    args = cli.parse_args()
    init()
    run(args.study, args.limit)


if __name__ == "__main__":
    main()
