"""只读给定截止日的原始交叉结果，逐个年度重启统计，再定位相邻参数。"""

import argparse
import json
from time import perf_counter

import numpy as np
import pandas as pd
from numba import njit, prange

from . import decision_cross as dc, pair_cross as pc, reversal_cross as cross, utility
from .common import digest, dump, init, table
from ..settings import require

FIELDS = ("hold", "trail", "take", "stop", "signals", "protect", "atr10", "cap")
QUANTILES = (0, 0.05, 0.25, 0.5, 0.75, 0.95, 0.99, 1)
BAD = -1e8


def adjacent(sales, menu):
    full = menu.merge(
        sales.reset_index(names="sell"), on="sell", how="left", validate="many_to_one"
    )
    require(
        full.family.notna().all()
        and full.id.is_unique
        and (full.id == np.arange(len(full))).all(),
        "退出标签不符",
    )
    edges = []
    for key in FIELDS:
        other = ["family"] + [k for k in FIELDS if k != key]
        seq = full.sort_values([*other, key], kind="stable")
        other_ids = seq.groupby(other, sort=False).id.shift().dropna().astype(int)
        me = seq.id.loc[other_ids.index].to_numpy()
        for a, b in zip(me, other_ids.to_numpy(), strict=True):
            if (
                key == "signals"
                and int(full.signals.iat[a]) ^ int(full.signals.iat[b]) != 1
            ):
                continue
            edges.extend([(int(a), int(b), key), (int(b), int(a), key)])
    frame = (
        pd.DataFrame(edges, columns=["side", "alt", "changed"])
        .sort_values(["side", "alt"])
        .reset_index(drop=True)
    )
    require(
        frame.drop_duplicates(["side", "alt"]).shape == frame.shape
        and frame.side.nunique() == len(menu),
        "邻居缺失或重复",
    )
    ptr = np.searchsorted(frame.side, np.arange(len(full) + 1))
    return frame, ptr, frame.alt.to_numpy(dtype=np.int32)


@njit(parallel=True, cache=True)
def scorebook(x, ma, mb):
    primary = np.empty((len(ma), len(mb)), np.float64)
    robust = np.empty_like(primary)
    for i in prange(len(ma)):
        for j in range(len(mb)):
            total = 0.0
            low = 1e100
            for k in range(len(x)):
                r = x[k, ma[i], mb[j]]
                v = utility.scores(r["equity"], r["n"], r["w"], r["dd"])[0]
                if k == 0:
                    primary[i, j] = v
                low = min(v, low)
                total += v
            robust[i, j] = 0.5 * (low + total / len(x)) if low > BAD + 1 else BAD
    return primary, robust


@njit(parallel=True, cache=True)
def local(robust, ptr, neighbors):
    values = np.empty_like(robust)
    for i in prange(len(robust)):
        for j in range(robust.shape[1]):
            total = lo = robust[i, j]
            count = 1
            for k in range(ptr[i], ptr[i + 1]):
                a = robust[neighbors[k], j]
                lo = min(lo, a)
                total += a
                count += 1
            for k in range(ptr[j], ptr[j + 1]):
                a = robust[i, neighbors[k]]
                lo = min(lo, a)
                total += a
                count += 1
            values[i, j] = (lo + total / count) * 0.5 if lo > BAD + 1 else BAD
    return values


def rows(values, a, b, test):
    return [
        dict(
            test=test,
            first=int(a),
            second=int(b),
            begin=y,
            **{k: r[k] for k in pc.DTYPE.names},
        )
        for r, y in zip(values, pc.SAMPLES[test][1], strict=True)
    ]


def compare(root, tag, algo, spec, edges, ptr, links):
    path = root / tag / algo
    index = json.loads((root / tag / "audit.json").read_bytes())
    require(index["files"][algo] == digest(path / "audit.json"), "分组索引失配")
    x, ma, mb = cross.read(path)
    p, v = scorebook(x, ma, mb)
    u = local(v, ptr, links)
    first, second = int(spec.baseline_yes), int(spec.baseline_no)
    wins = [("baseline", first, second)]
    distribution = []
    for metric, m in [("initial", p), ("balanced", v), ("nearby", u)]:
        a, b = np.unravel_index(m.argmax(), m.shape)
        if m[a, b] > BAD + 1:
            wins.append((metric, a, b))
        valid = m[m > BAD + 1]
        q = np.quantile(valid, QUANTILES) if len(valid) else [np.nan] * len(QUANTILES)
        distribution.append(
            dict(
                metric=metric,
                nominal=m.size,
                eligible=len(valid),
                baseline=m[first, second],
                better=int((valid > m[first, second] + 1e-10).sum()),
                **{
                    "q" + str(int(100 * f)): s
                    for f, s in zip(QUANTILES, q, strict=True)
                },
            )
        )
    selected = []
    details = []
    for metric, i, j in wins:
        selected.append(
            dict(
                metric=metric,
                first=int(i),
                second=int(j),
                initial=p[i, j],
                balanced=v[i, j],
                nearby=u[i, j],
            )
        )
        for side, k in [("yes", i), ("no", j)]:
            for r in edges[edges.side.eq(k)].itertuples():
                a, b = (r.alt, j) if side == "yes" else (i, r.alt)
                details.append(
                    dict(
                        metric=metric,
                        first=int(a),
                        second=int(b),
                        initial=p[a, b],
                        balanced=v[a, b],
                        nearby=u[a, b],
                        branch=side,
                        field=r.changed,
                    )
                )
    return [
        pd.DataFrame(y).assign(algo=algo, train=tag)
        for y in (selected, details, distribution)
    ]


def train(root, tag):
    tic = perf_counter()
    sales, menu, cases, _ = (pd.read_csv(root / p) for p in dc.FILES)
    edges, ptr, links = adjacent(sales, menu)
    out = []
    for r in cases.itertuples():
        out.append(compare(root, tag, r.algo, r, edges, ptr, links))
        print(tag, r.algo, round(perf_counter() - tic, 2), flush=True)
    target = root / "grade" / tag
    tables = [pd.concat(z, ignore_index=True) for z in zip(*out, strict=True)]
    for name, data in zip(
        ("winners", "sensitivity", "summary", "adjacency"),
        [*tables, edges],
        strict=True,
    ):
        table(target / (name + ".csv"), data)
    dump(
        target / "audit.json",
        dict(
            source=digest(__file__),
            input=digest(root / tag / "audit.json"),
            end=pc.SAMPLES[tag][2] - 1,
            files={p.name: digest(p) for p in target.glob("*.csv")},
        ),
    )


def review(root, case):
    q = []
    for tag in pc.SAMPLES:
        src = root / "grade" / tag
        meta = json.loads((src / "audit.json").read_bytes())
        require(
            meta["input"] == digest(root / tag / "audit.json")
            and meta["source"] == digest(__file__),
            "训练资料变动",
        )
        for table_name in ("winners", "sensitivity"):
            value = pd.read_csv(dc.nested.read(src, table_name + ".csv"))
            q.append(value.assign(group=table_name))
    queries = pd.concat(q, ignore_index=True).fillna(
        {"branch": "center", "field": "center"}
    )
    keys = ["algo", "first", "second"]
    records = []
    for algo, part in queries[keys].drop_duplicates().groupby("algo"):
        for test in pc.SAMPLES:
            x, ma, mb = cross.read(root / test / algo)
            for r in part.itertuples():
                records.extend(
                    [
                        dict(algo=algo, **v)
                        for v in rows(
                            x[:, ma[r.first], mb[r.second]], r.first, r.second, test
                        )
                    ]
                )
            del x
    book = pd.DataFrame(records)
    book["win"] = book.w / book.n.where(book.n > 0)
    outcomes = utility.annotate(book)
    score = queries.merge(outcomes, on=keys, how="left")
    require(
        len(score) == len(queries) * 12 and score.equity.notna().all(),
        "转移结果缺少年度",
    )
    ctrl = score[
        (score.train == "past")
        & score.metric.eq("baseline")
        & score.group.eq("winners")
        & score.test.ne("formation")
    ]
    src = dc.dr.DIR / ("base" if case == "base" else "formal")
    raw = pd.read_csv(dc.nested.read(src, "performance.csv"))
    compare = ctrl.merge(
        raw[raw.scenario == dc.PRIMARY[case]],
        on=["algo", "begin"],
        suffixes=("", "_again"),
        validate="one_to_one",
    )
    require(
        len(compare) == len(ctrl)
        and all(
            np.allclose(compare[k], compare[k + "_again"], atol=1e-9, rtol=1e-9)
            for k in pc.DTYPE.names
        ),
        "行动基准复核未通过",
    )
    target = root / "grade"
    table(target / "transfer.csv", score)
    dump(
        target / "audit.json",
        dict(
            source=digest(__file__),
            rows=len(score),
            checks=len(compare),
            files={"transfer.csv": digest(target / "transfer.csv")},
        ),
    )
    print(case, len(score), len(compare), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=tuple(dc.PRIMARY))
    parser.add_argument("phase", choices=[*pc.SAMPLES, "review"], nargs="+")
    parser.add_argument("--pilot", action="store_true")
    args = parser.parse_args()
    init()
    root = dc.folder(args.case, args.pilot)
    for tag in args.phase:
        if tag == "review":
            review(root, args.case)
        else:
            train(root, tag)


if __name__ == "__main__":
    main()
