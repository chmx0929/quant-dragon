"""单独处理名次观察账户的退市归零。未改变原实验文件与正式策略。"""

from contextlib import contextmanager
import argparse
import json
from time import perf_counter
from unittest.mock import patch
import numpy as np
import pandas as pd

from . import (
    catalog_change as cc,
    catalog_speed as fast,
    rank_records as rec,
    relearn as rl,
    settlement_catalog as sc,
    voter_loss as vl,
)
from .common import init, table, dump, digest
from ..settings import require


DIR = vl.DIR / "terminal"
RAW = rec.reverse
OLD = rec.scores


def reverse(nav, count, wins, stop, lengths):
    mask = nav[:, -1] <= 0
    if not mask.any():
        return RAW(nav, count, wins, stop, lengths)
    require((nav >= 0).all() and np.isfinite(nav).all(), "净值负数或缺失")
    x = nav.copy()
    x[mask] = np.maximum(1.0e-120, nav[mask])
    result = RAW(x, count, wins, stop, lengths)
    for i in np.flatnonzero(mask):
        gone = int(np.argmax(nav[i] == 0))
        require(
            (nav[i, gone:] == 0).all() and (np.diff(count[i, gone:]) == 0).all(),
            "已归零账户再次成交",
        )
        for j, end in enumerate(stop):
            if end <= gone:
                continue
            for k, span in enumerate(lengths):
                first = end - span if span else 0
                if first < 0:
                    continue
                record = result[i, j, k]
                record[2] = 0.0
                record[3] = 1.0 if first <= gone else 0.0
                if first > gone:
                    require(record[0] == record[1] == 0, "归零后存在平仓")
    return result


def scores(a):
    normal = OLD(a)
    return np.where((a[..., 0] > 0) & (a[..., 2] == 0), -1.0e8, normal)


@contextmanager
def terminal():
    with patch.object(rec, "reverse", reverse), patch.object(rec, "scores", scores):
        yield


def trial(key, left, right, source, kind):
    tic = perf_counter()
    folder = DIR / kind / key
    path = folder / "audit.json"
    if path.exists():
        completed = json.loads(path.read_bytes())
        require(
            completed["code"] == digest(__file__)
            and completed["inputs"] == digest(source)
            and all(digest(folder / k) == v for k, v in completed["files"].items()),
            "终值修订依赖改变",
        )
        return completed["changes"]
    checks = []
    original = rl.precise

    def detailed(data, kinds):
        with patch.object(rec, "scores", OLD):
            old = original(data, kinds)
        actual = original(data, kinds)
        n = (data[:, :, 0] >= 4).all(axis=0)
        lost = (data[:, :, 2] == 0) & n
        m = lost.any(axis=0)
        grades = scores(data)
        require(np.isfinite(grades[:, n]).all(), "有效投票分数缺失")
        require(((data[:, :, 3] == 1) | ~lost).all(), "失去本金未报告完全回撤")
        require(
            (
                grades[1, n & lost[0] & ~lost[1]] > grades[0, n & lost[0] & ~lost[1]]
            ).all(),
            "第一名归零后不应再领先",
        )
        checks.append(
            dict(
                failed=int(m.sum()),
                left=int(lost[0].sum()),
                right=int(lost[1].sum()),
                both=int(lost.all(axis=0).sum()),
                share_before=old["share"],
                share_after=actual["share"],
                rerouted=old["second"] != actual["second"],
                full_changed=old["full"] != actual["full"],
            )
        )
        return actual

    with fast.faster(), terminal(), patch.object(rl, "precise", detailed):
        result, review = rl.replay(left, right, folder / "paths")
    audit = pd.DataFrame(checks)
    require(len(audit) == len(review), "月份观察行数不符")
    audit["update"] = review["update"].to_numpy()
    audit["through"] = review.through.to_numpy()
    audit["effect"] = audit.share_after - audit.share_before
    changes = dict(
        key=key,
        voters=len(json.loads(source.read_bytes())["failed"]),
        ballots=int(audit.failed.sum()),
        first=int(audit.left.sum()),
        second=int(audit.right.sum()),
        affected=int(audit.effect.abs().gt(1.0e-10).sum()),
        shifted=int((audit.rerouted | audit.full_changed).sum()),
    )
    table(folder / "checks.csv", audit)
    table(folder / "scores.csv", result)
    dump(
        path,
        dict(
            code=digest(__file__),
            inputs=digest(source),
            changes=changes,
            files={
                f: digest(folder / f)
                for f in ("checks.csv", "scores.csv", "paths/audit.json")
            },
        ),
    )
    print(changes, round(perf_counter() - tic, 2), flush=True)
    return changes


def issues(kind, partial=False):
    root = vl.DIR / kind
    if not partial:
        info = json.loads((root / "audit.json").read_bytes())
        require(info["source"] == digest(vl.__file__), "观察账户源程序变化")
    hits = {}
    for f in sorted(root.glob("*.json")):
        if f.name == "audit.json":
            continue
        info = json.loads(f.read_bytes())
        require(
            info["code"] == digest(vl.__file__) and info["key"] == f.stem,
            "账户审计批次混用",
        )
        if info["failed"]:
            hits[f.stem] = f
    if not partial:
        q = pd.read_csv(vl.nested.read(root, "losses.csv"))
        require(set(q.key) == set(hits), "漏计归零样本")
    return hits


def batch(kind, partial):
    wanted = issues(kind, partial)
    result = []
    if wanted:
        if kind == "catalog":
            a, b = sc.inputs()
            _, items = cc.source()
            for key, f in wanted.items():
                result.append(
                    trial(
                        key, cc.build(a, items[key]), cc.build(b, items[key]), f, kind
                    )
                )
        else:
            for key, left, right in vl.sources(kind):
                if key in wanted:
                    result.append(trial(key, left, right, wanted[key], kind))
    require(len(wanted) == len(result), "归零账户复核不全")
    if not partial:
        summary = pd.DataFrame(
            result, columns="key voters ballots first second affected shifted".split()
        )
        table(DIR / kind / "tests.csv", summary)
        dump(
            DIR / kind / "audit.json",
            dict(
                cases=len(summary),
                method=digest(__file__),
                source=digest(vl.DIR / kind / "audit.json"),
                files={"tests.csv": digest(DIR / kind / "tests.csv")},
            ),
        )
    print(kind, len(result), flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("kinds", choices=["catalog", "market", "width"], nargs="+")
    p.add_argument("--partial", action="store_true")
    args = p.parse_args()
    init()
    for k in args.kinds:
        batch(k, args.partial)


if __name__ == "__main__":
    main()
