"""合并多种历史观察之后，将名次开关用于不同的实际买点并重做排序和交易。"""

import argparse
from time import perf_counter
import numpy as np
import pandas as pd
from . import (
    ballot_pool as bp,
    bank,
    catalog_speed as fast,
    joint_grade as jg,
    joint_input as ji,
    lookback_grid as lk,
    market_grid as mg,
    nested,
    relearn as rl,
    signal_history as sh,
    signal_stress as ss,
)
from .common import init, table, digest, dump
from ..settings import require

SOURCE = bp.DIR / "full"
DIR = SOURCE / "execution"


def clocks():
    settings = pd.read_csv(nested.read(SOURCE, "primary.csv")).drop_duplicates("group")
    q = settings[["group", "path"]].reset_index(drop=True)
    unique, reverse = np.unique(q.path, return_inverse=True)
    q["slot"] = reverse
    with np.load(nested.read(SOURCE, "switches.npz")) as f:
        t = bp.read(rl.DIR / "control")
        require(np.array_equal(f["updates"], t["update"]), "确认月错位")
        masks = f["keys"][unique]
    return q, masks


def jobs(name, x, y):
    left, right = ji.load(True), ji.load(False)
    plans, market = jg.markets(
        pd.concat([left.report, right.report], ignore_index=True)
    )
    n = len(x.days)
    if name == "market":
        for key, mask in market.items():
            yield (
                key,
                mg.DIR / key / "paths",
                ss.raw(left, x, 10, 10, mask[:n]),
                ss.raw(right, y, 10, 10, mask[n:]),
            )
    else:
        mask = market[plans.key.iat[0]]
        for a, b in lk.variants():
            key = str(a) + "_" + str(b)
            yield (
                key,
                lk.DIR / key / "paths",
                ss.raw(left, x, a, b, mask[:n]),
                ss.raw(right, y, a, b, mask[n:]),
            )


def refresh(left, right, source, switches):
    ballot = bp.read(source)
    compare = np.stack([ballot.second, ballot.full])[None]
    keys = np.concatenate([switches, compare], axis=0)
    frames = []
    for early, z, prior in ((True, left, None), (False, right, left)):
        with fast.faster():
            grade, enabled = rl.schedule(z, prior)
        tensor = bp.paths(z, grade, enabled, early)
        frame = bp.score(z, tensor, keys, early)
        frames.append(frame)
        del tensor, grade, enabled
    report = pd.concat(frames, ignore_index=True)
    raw = report[report.path == len(switches)]
    expected = pd.read_csv(nested.read(source, "scores.csv"))
    matched = raw.merge(expected, on=["algo", "begin"], validate="one_to_one")
    require(
        len(matched) == len(expected) == len(rl.PROFILES) * 9
        and all(
            np.allclose(matched[c + "_x"], matched[c + "_y"], rtol=1e-10, atol=1e-10)
            for c in bank.DAILY
        ),
        "改动后的独立投票与全路径不同",
    )
    return report.rename(columns={"path": "slot"})


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("name", choices=["market", "width"])
    cli.add_argument("--limit", type=int, default=0)
    a = cli.parse_args()
    init()
    clock = perf_counter()
    x, y = sh.original(True), sh.original(False)
    q, keys = clocks()
    output = DIR / (a.name + ("_trial" if a.limit else ""))
    methods = pd.concat(
        [q, pd.DataFrame([dict(group="individual", path=-1, slot=len(keys))])],
        ignore_index=True,
    )
    table(output / "policies.csv", methods)
    reports = []
    for i, (key, src, left, right) in enumerate(jobs(a.name, x, y)):
        if a.limit and i >= a.limit:
            break
        path = output / key
        if (path / "audit.json").exists():
            import json

            stamp = json.loads((path / "audit.json").read_bytes())
            require(
                stamp["source"] == digest(__file__)
                and stamp["inputs"] == digest(src / "audit.json"),
                "原始投票变化",
            )
            q1 = pd.read_parquet(nested.read(path, "scores.parquet"))
        else:
            q1 = refresh(left, right, src, keys)
            if i == 0:
                expect = pd.read_parquet(nested.read(SOURCE, "scores.parquet"))
                criteria = methods[methods.path >= 0].drop_duplicates("path")[
                    ["path", "slot"]
                ]
                match = q1.merge(criteria, on="slot").merge(
                    expect, on=["begin", "algo", "path"], validate="one_to_one"
                )
                require(
                    len(match) == len(keys) * 171
                    and all(
                        np.allclose(
                            match[c + "_x"], match[c + "_y"], atol=1e-10, rtol=1e-10
                        )
                        for c in bank.DAILY
                    ),
                    "合并信号基准不同",
                )
            table(path / "scores.parquet", q1)
            dump(
                path / "audit.json",
                dict(
                    source=digest(__file__),
                    inputs=digest(src / "audit.json"),
                    files={"scores.parquet": digest(path / "scores.parquet")},
                ),
            )
        reports.append(q1.assign(key=key))
        print(a.name, i + 1, key, len(q1), round(perf_counter() - clock, 2), flush=True)
    report = pd.concat(reports, ignore_index=True)
    table(output / "scores.parquet", report)
    dump(
        output / "audit.json",
        dict(
            choices=len(keys),
            source=digest(__file__),
            total=len(report),
            runs=len(reports),
            files={k: digest(output / k) for k in ["policies.csv", "scores.parquet"]},
        ),
    )


if __name__ == "__main__":
    main()
