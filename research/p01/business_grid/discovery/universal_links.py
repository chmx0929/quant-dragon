"""完整年度技术池中可以用到的所有归属。纳入受其他同群、概念价格影响的潜在入口。"""

from time import perf_counter
import argparse
import json
from unittest.mock import patch
import numpy as np
import pandas as pd
from numba import njit
from . import (
    alignment as al,
    anchor,
    bank,
    blend_grid as bg,
    cohorts,
    lagged,
    links,
    menu_cases,
    panel,
    recipes,
    roster,
)
from .common import init, table, dump, digest
from ..settings import require


def root():
    return roster.directory() / "attribution"


def axes(spec):
    rows = []
    modes = ("priority", "agree", "clear", "backed")
    for m in spec.itertuples():
        r = m.entry
        args = []
        for values in (recipes.SORT, recipes.THEMES, recipes.QUALITY):
            args.append(r % len(values))
            r //= len(values)
        rows.append((r, *reversed(args), m.market, modes.index(m.mode)))
    return np.asarray(rows, np.int32)


@njit(cache=True)
def possible(shape, profile, market, days, limits):
    test = np.zeros(len(shape), np.bool_)
    for i in range(len(shape)):
        for k in range(len(limits)):
            m = limits[k]
            if shape[i, m[0]] and profile[i, m[1]] and market[m[4], days[i]]:
                test[i] = True
                break
    return test


def inventory(a, b):
    rows = []
    tic = perf_counter()
    limits = np.unique(axes(b.book)[:, :5], axis=0)
    with lagged.alternate(a):
        for start, end in links.blocks(a.p):
            frame = panel.block(a, start)
            x = panel.aligned(a, frame, "priority")
            # 仅做无损压缩。形态中的三个概念相关条件放至最宽，产生正式信号时恢复实际值。
            broad = x.assign(c_r1=-9999.0, c_r5=9999.0, companions=9999.0)
            shapes = recipes.shapes(broad)
            require(not (recipes.shapes(x) & ~shapes).any(), "潜在触发全集少于实际")
            eligible = possible(
                shapes,
                recipes.filters(x)[0],
                b.tags.gates,
                x.t.to_numpy() - a.begin,
                limits,
            )
            chosen = frame.loc[x.index[eligible]]
            wanted = [
                "t",
                "j",
                "wave",
                *panel.GROUP,
                *lagged.FIELDS,
                "agree",
                *panel.TECH,
            ]
            cols = list(dict.fromkeys(w for w in wanted if w in chosen))
            rows.append(chosen[cols])
            print(
                "eligible",
                start,
                end,
                int(eligible.sum()),
                round(perf_counter() - tic, 1),
                flush=True,
            )
    q = pd.concat(rows, ignore_index=True)
    require(
        not q.duplicated(["t", "j"]).any() and q.t.is_monotonic_increasing,
        "标签待查清单有重复",
    )
    require(q.k.ge(0).all() and not a.risk.all[q.t, q.j].any(), "缺少首选或有买入风险")
    core = menu_cases.rows(b)
    compare = core[["t", "j", "k"]].drop_duplicates()
    require(
        len(q.merge(compare, validate="one_to_one")) == len(compare),
        "潜在触发全集不能覆盖实际候选",
    )
    table(root() / "potential.parquet", q)
    dump(
        root() / "subset.json",
        dict(n=len(q), entered=len(compare), sha=digest(root() / "potential.parquet")),
    )
    return q


def get():
    f = root() / "potential.parquet"
    require(
        json.loads((root() / "subset.json").read_bytes())["sha"] == digest(f),
        "归属待查清单变化",
    )
    return pd.read_parquet(f)


def read(q, proof=True):
    info = json.loads((root() / "summary.json").read_bytes())
    require(info["pool"] == digest(root() / "potential.parquet"), "联动依据变化")
    values = []
    for key in ["candidates.parquet", "witnesses.parquet"]:
        if not proof and key.startswith("witness"):
            break
        require(info["hash"][key] == digest(root() / key), "外部证据变动")
        values.append(pd.read_parquet(root() / key))
    if proof:
        al.audit(*values, q)
    else:
        al.cross(values[0], q)
    return values


def build(a, q):
    z, e = al.build(a, q)
    checks = al.audit(z, e, q)
    files = ["candidates.parquet", "witnesses.parquet"]
    for key, data in zip(files, (z, e), strict=True):
        table(root() / key, data)
    counts = z.groupby("row").size()
    info = dict(
        groups=len(z),
        peers=len(e),
        total=len(q),
        multiple=int(counts.gt(1).sum()),
        peak=int(counts.max()),
        maxerr=checks,
        hash={f: digest(root() / f) for f in files},
        pool=digest(root() / "potential.parquet"),
    )
    dump(root() / "summary.json", info)
    print(info, flush=True)
    return z, e


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument(
        "steps",
        nargs="+",
        choices=("stock", "links", "flows", "answers", "external", "assemble"),
    )
    opts = cli.parse_args()
    init()
    with bg.active("lagged"), patch.object(al, "folder", root):
        a = bg.sources("lagged")
        if "stock" in opts.steps:
            b = bank.restore("technical", a)
            q = inventory(a, b)
            del b
        else:
            q = get()
        if set(opts.steps) == {"stock"}:
            return
        if "links" in opts.steps:
            z, e = build(cohorts.augment(a), q)
        else:
            z, e = read(q)
        for step in opts.steps:
            if step in ("flows", "answers", "external"):
                anchor.prepare(a, z, e, step)
            if step == "assemble":
                frame = anchor.indicators(z, e, "all")
                name = root() / "confidence.parquet"
                table(name, frame)
                dump(
                    name.with_suffix(".json"),
                    dict(
                        rows=len(frame),
                        hash=digest(name),
                        source=digest(root() / "summary.json"),
                        facts={
                            k: digest(root() / "facts" / (k + ".parquet"))
                            for k in ("flows", "answers", "external")
                        },
                    ),
                )
                print(frame.shape, flush=True)


if __name__ == "__main__":
    main()
