"""从已核实的换股结算出发，原试验只允许复用与换股事件完全不相交的方案。"""

import argparse
import json
from time import perf_counter
import pandas as pd

from . import (
    catalog_change as cc,
    catalog_speed as fast,
    early_settlement as es,
    market_grid as mg,
    nested,
    relearn as rl,
    settlement_catalog as sc,
    settlement_reach as sr,
)
from .common import init, table, dump, digest
from ..settings import require

DIR = sc.DIR
RESUMED = DIR / "resume"


def locations():
    q, cases = cc.source()
    revised = set(pd.read_csv(nested.read(sr.DIR, "variants.csv")).key)
    require(revised.issubset(set(cases)), "存在未定义检查")
    for i, (key, item) in enumerate(cases.items()):
        original = cc.DIR / key
        if key in revised:
            path = DIR / key
            rule = "adjusted"
        elif (original / "done.json").exists():
            path = original
            rule = "unchanged"
        else:
            path = RESUMED / key
            rule = "new"
        yield i, key, item, path, rule


def read(path, rule, key):
    revised = rule == "adjusted"
    label = path / ("done.json" if rule == "unchanged" else "audit.json")
    record = json.loads(label.read_bytes())
    require(record["key"] == key, "用错参数")
    if rule == "unchanged":
        require(record["code"] == digest(cc.__file__), "原始脚本变化")
    else:
        module = sc if revised else None
        require(
            record["basis"] == digest(es.DIR / "past/audit.json")
            and record["source"] == digest(module.__file__ if module else __file__),
            "修订基准变化",
        )
    require(
        all(digest(path / f) == h for f, h in record["files"].items()), "归档哈希变化"
    )
    return pd.read_csv(path / "outcome.csv").assign(key=key)


def run(part, total):
    tic = perf_counter()
    a, b = sc.inputs()
    _, _, limit = sr.risk_dates()
    trials = list(locations())
    count = 0
    for i, key, item, path, rule in trials:
        if i % total != part:
            continue
        if rule != "new" or (path / "audit.json").exists():
            read(path, rule, key)
            continue
        left = cc.build(a, item)
        require(
            not any(sr.reaches(p, s, limit) for p, s in left.view[3]),
            "换股影响范围扩大",
        )
        right = cc.build(b, item)
        fixed = pd.concat(
            [mg.stable(left, a[2], True), mg.stable(right, b[2], False)],
            ignore_index=True,
        )
        with fast.faster():
            result, _ = rl.replay(left, right, path / "paths", original=i == 0)
        summary = pd.concat(
            [result.assign(ranked=True), fixed.assign(ranked=False)], ignore_index=True
        )
        table(path / "outcome.csv", summary)
        dump(
            path / "audit.json",
            dict(
                key=key,
                basis=digest(es.DIR / "past/audit.json"),
                source=digest(__file__),
                files={
                    k: digest(path / k) for k in ("outcome.csv", "paths/audit.json")
                },
            ),
        )
        count += 1
        print(
            i + 1, len(trials), key, count, round(perf_counter() - tic, 1), flush=True
        )


def combine():
    frames = []
    report = []
    q, _ = cc.source()
    for i, key, item, path, rule in locations():
        corrected = read(path, rule, key)
        observed = cc.DIR / key
        change = -1
        if rule == "adjusted" and (observed / "done.json").exists():
            changed = read(observed, "unchanged", key)
            index = ["begin", "algo", "ranked"]
            cols = ["n", "w", "equity", "dd", "combined"]
            x = corrected.set_index(index)[cols].sort_index()
            y = changed.set_index(index)[cols].sort_index()
            require(x.index.equals(y.index), "历史修订账户不对应")
            change = int(((x - y).abs() > 1.0e-10).any(axis=1).sum())
        report.append(
            dict(
                number=i,
                key=key,
                rule=rule,
                rows=len(corrected),
                changed=change,
                source=digest(path / "outcome.csv"),
            )
        )
        frames.append(corrected)
    df = q.merge(pd.concat(frames, ignore_index=True), on="key", validate="one_to_many")
    require(
        len(df) == len(q) * 2 * 9 * len(rl.PROFILES)
        and not df.duplicated(["key", "ranked", "algo", "begin"]).any(),
        "参数试验未全部核实",
    )
    table(DIR / "scores.parquet", df)
    log = pd.DataFrame(report)
    table(DIR / "correction.csv", log)
    dump(
        DIR / "audit.json",
        dict(
            source=digest(__file__),
            jobs=len(log),
            rows=len(df),
            files={k: digest(DIR / k) for k in ("scores.parquet", "correction.csv")},
        ),
    )
    print(log.groupby("rule").rows.agg(["size", "sum"]).to_string(), flush=True)


def main():
    init()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--part", type=int, default=0)
    parser.add_argument("--total", type=int, default=1)
    parser.add_argument("--merge", action="store_true")
    args = parser.parse_args()
    require(0 <= args.part < args.total, "分片越界")
    if not args.merge:
        run(args.part, args.total)
    if args.total == 1 or args.merge:
        combine()


if __name__ == "__main__":
    main()
