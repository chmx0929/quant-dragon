"""两套价格窗口、市场条件、切换条件联合回测。含全路径对应和独立成交核对。"""

import argparse
from itertools import product
import json
from time import perf_counter
from types import SimpleNamespace

import numpy as np
import pandas as pd
from . import (
    compact_grid as cg,
    joint_grade as jg,
    joint_kernel as jk,
    nested,
    relearn as rl,
)
from .common import init, digest, dump, table
from ..settings import require


DIR = jg.ji.DIR / "performance"
VALUES = jg.PROFILES
BATCH = np.array(list(product(range(len(jg.WIDTHS)), repeat=2)), dtype=np.int32)
SPLITS = tuple(range(2018, 2027))


def data():
    past = jg.prepare(True)
    recent = jg.prepare(False)
    conditions, keys = jg.markets(
        pd.concat([past.data.report, recent.data.report], ignore_index=True)
    )
    dates, ends = jg.calendar(past, recent)
    kinds = tuple(pd.unique(past.book.template))
    require(kinds == (3, 6) and past.book.equals(recent.book), "模板和预定不符")
    labels, climates = cg.climates()
    templates = pd.Index(kinds).get_indexer(past.book.template).astype(np.int32)
    shapes = pd.factorize(past.book.setup)[0].astype(np.int32)
    return SimpleNamespace(
        past=past,
        recent=recent,
        conditions=conditions,
        keys=keys,
        templates=templates,
        shapes=shapes,
        dates=dates,
        ends=ends,
        labels=labels,
        climates=climates,
    )


def read(z, key):
    with np.load(nested.read(jg.DIR / key, "signals.npz")) as f:
        mask = f["market"]
        require(
            np.array_equal(f["updates"], z.dates)
            and np.array_equal(f["ends"], z.ends)
            and np.array_equal(f["widths"], jg.WIDTHS)
            and np.array_equal(z.keys[key], mask),
            "月历或情绪时点错位",
        )
        return (
            f["grade"],
            np.unpackbits(f["enabled"], axis=2, count=len(mask)).astype(bool),
            mask,
        )


def route(z, grade, widths=BATCH):
    local = jk.top(grade, z.templates, z.shapes, 2)
    return jk.combine(grade, local, z.shapes, widths)


def direct(z, grade, choices, commands):
    for k in commands:
        a, b = BATCH[k]
        groups = np.where(z.templates == 0, a, b)
        scores = grade.transpose(0, 3, 1, 2)[groups, np.arange(len(groups))].transpose(
            1, 2, 0
        )
        wanted = np.stack(
            [rl.rg.top(x, z.shapes, 0.0, np.arange(len(x)), len(x)).T for x in scores]
        )
        require(np.array_equal(wanted, choices[k]), "两段排名与原始 144 条排名不符")


def simulation(section, z, choices, widths, mask, gate, climates):
    dates = z.dates.searchsorted(section.days, "right") - 1
    periods = range(2018, 2022) if section.early else range(2022, 2027)
    starts = np.array(
        [max(0, int(section.days.searchsorted(f"{y}0101")) - 1) for y in periods]
    )
    require(
        len(mask) == len(section.days) and len(gate[0, 0]) == len(section.days),
        "情绪或胜率门长度不符",
    )
    return jk.accounts(
        choices,
        widths,
        z.templates,
        section.data.picks[:, 1],
        section.data.sold[:, 1],
        *section.pricing,
        dates,
        section.hot,
        section.bull,
        mask,
        gate,
        climates,
        len(VALUES),
        starts,
    )


def run_one(z, grade, gate, mask, widths=BATCH, climates=None, check=False):
    if climates is None:
        climates = z.climates
    choices = route(z, grade, widths)
    if check:
        direct(z, grade, choices, range(len(BATCH)))
    boundary = len(z.past.days)
    out = []
    for section, sl in (
        (z.past, slice(0, boundary)),
        (z.recent, slice(boundary, None)),
    ):
        out.append(
            simulation(section, z, choices, widths, mask[sl], gate[:, :, sl], climates)
        )
    scores = np.concatenate(out, axis=-2)
    n, w, wealth, dd = np.moveaxis(scores, -1, 0)
    require(
        np.isfinite(scores).all()
        and (wealth > 0).all()
        and ((dd >= 0) & (dd <= 1)).all()
        and (w <= n).all()
        and (w >= 0).all(),
        "结果取值异常",
    )
    return scores


def compare(expected, labels, folder):
    q = pd.read_parquet(nested.read(folder, "scores.parquet"))
    idx = pd.MultiIndex.from_product(
        [labels, VALUES, SPLITS], names=["state", "algo", "begin"]
    )
    other = (
        q.set_index(list(idx.names))
        .loc[idx, rl.bank.DAILY]
        .to_numpy(float)
        .reshape(expected.shape)
    )
    mismatch = np.argwhere(~np.isclose(expected, other, rtol=1e-11, atol=1e-11))
    if len(mismatch):
        key = tuple(mismatch[0])
        raise ValueError(f"{folder} 指标不同 {key} {expected[key]} {other[key]}")
    return len(idx)


def initial(scores, labels):
    checked = 0
    for i, (a, b) in enumerate(BATCH):
        root = cg.DIR / "width" / f"{jg.WIDTHS[a]}_{jg.WIDTHS[b]}"
        if (root / "audit.json").is_file():
            checked += compare(scores[i], labels, root)
    require(checked > 0, "未核对单独窗口")
    return checked


def run(limit):
    tic = perf_counter()
    z = data()
    table(DIR / "cases.csv", z.conditions)
    table(
        DIR / "pairs.csv",
        pd.DataFrame(np.array(jg.WIDTHS)[BATCH], columns=["w3", "w6"]),
    )
    manifest = []
    source = digest(__file__)
    kernel = digest(jk.__file__)
    for i, key in enumerate(z.keys):
        if limit and i >= limit:
            return
        folder = DIR / key
        if (folder / "audit.json").is_file():
            audit = json.loads((folder / "audit.json").read_bytes())
            require(
                audit["kernel"] == kernel
                and audit["source"] == source
                and audit["input"] == digest(nested.read(jg.DIR / key, "signals.npz")),
                "研究底稿变化",
            )
            nested.read(folder, "scores.npz")
        else:
            grade, gate, mask = read(z, key)
            scores = run_one(z, grade, gate, mask, check=i == 0)
            verified = initial(scores, z.labels) if i == 0 else 0
            folder.mkdir(parents=True, exist_ok=True)
            np.savez_compressed(
                folder / "scores.npz",
                scores=scores,
                labels=z.labels,
                methods=VALUES,
                years=SPLITS,
            )
            audit = dict(
                key=key,
                count=int(scores.size // 4),
                matched=verified,
                source=source,
                kernel=kernel,
                input=digest(nested.read(jg.DIR / key, "signals.npz")),
                files={"scores.npz": digest(folder / "scores.npz")},
            )
            dump(folder / "audit.json", audit)
        manifest.append(
            dict(
                key=key,
                sha=audit["files"]["scores.npz"],
                rows=audit["count"],
                checks=audit["matched"],
            )
        )
        print(
            i + 1,
            len(z.keys),
            audit["matched"],
            round(perf_counter() - tic, 2),
            flush=True,
        )
    record = pd.DataFrame(manifest)
    table(DIR / "records.csv", record)
    header = ["cases.csv", "pairs.csv", "records.csv"]
    dump(
        DIR / "audit.json",
        dict(
            inputs=len(z.conditions),
            windows=len(BATCH),
            climates=len(z.labels),
            profiles=len(VALUES),
            starts=len(SPLITS),
            canonical=int(record.rows.sum()),
            runs=int(
                len(z.conditions)
                * len(BATCH)
                * len(z.labels)
                * len(VALUES)
                * len(SPLITS)
            ),
            files={k: digest(DIR / k) for k in header},
            source=source,
            kernel=kernel,
        ),
    )


def verify():
    rows = []
    catalog = pd.read_csv(nested.read(DIR, "records.csv"))
    for i, key in enumerate(catalog.key):
        with np.load(nested.read(DIR / key, "scores.npz")) as f:
            scores = f["scores"]
            labels = f["labels"]
            require(
                np.array_equal(f["years"], SPLITS)
                and np.array_equal(f["methods"], VALUES),
                "年度或方法不一致",
            )
        if not i:
            width = initial(scores, labels)
            require(
                width == len(BATCH) * len(labels) * len(VALUES) * len(SPLITS),
                "单独窗口有缺口",
            )
        other = compare(
            scores[np.flatnonzero((np.asarray(jg.WIDTHS)[BATCH] == 10).all(axis=1))[0]],
            labels,
            cg.DIR / "market" / key,
        )
        rows.append(dict(key=key, market=other, width=width if not i else 0))
    q = pd.DataFrame(rows)
    table(DIR / "verification/checks.csv", q)
    dump(
        DIR / "verification/audit.json",
        dict(
            market=int(q.market.sum()),
            width=int(q.width.sum()),
            files={"checks.csv": digest(DIR / "verification/checks.csv")},
        ),
    )
    print(len(q), int(q.market.sum()), int(q.width.sum()), flush=True)


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--limit", type=int)
    cli.add_argument("--verify", action="store_true")
    args = cli.parse_args()
    init()
    if args.verify:
        verify()
    else:
        run(args.limit)


if __name__ == "__main__":
    main()
