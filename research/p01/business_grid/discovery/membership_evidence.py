"""将滞后的第三方同名历史名单与每个原池候选、两名同群见证者逐项比对。"""

import argparse
import json
from time import perf_counter
from unittest.mock import patch
import numpy as np
import pandas as pd
from . import membership_source as ms, semantic, cohorts, counter, blend_grid as bg
from .common import init, dump, table, digest
from ..settings import require

SOURCES = ("dc", "tdx", "kpl")
LAGS = (1, 5, 21)
DIR = ms.DIR / "comparison"


def attach(q):
    chunks = pd.read_csv(semantic.LINKS / "chunks.csv")
    pieces = []
    keys = ["t", "j", "k"]
    for item in chunks.itertuples():
        path = semantic.LINKS / f"attribution_{item.first}.parquet"
        require(item.sha256 == digest(path), "同群见证及股日数据变化")
        cols = keys + ["witness1", "witness2"]
        data = pd.read_parquet(path, columns=cols)
        pieces.append(data[data.k.ge(0)])
    z = pd.concat(pieces, ignore_index=True)
    src = q[
        keys + ["ranked", "clear", "age", "same", "supports", "sources", "rho1", "rho2"]
    ]
    out = src.reset_index(names="position")
    out = out[out.k.ge(0)]
    out = out.merge(z, on=keys, how="left", validate="one_to_one")
    # 主营已确认的一般同群可有在群同伴，但停牌等使 40 日配对不足。
    # -1 不得按最后一列股票解释，也不能算外部同伴命中。
    require(
        out.witness1.notna().all()
        and out.witness2.notna().all()
        and np.array_equal(out.witness1.lt(0), out.rho1.eq(-2))
        and np.array_equal(out.witness2.lt(0), out.rho2.eq(-2))
        and out.same.ge(1).all()
        and out.loc[out.clear.eq(1), "witness2"].ge(0).all()
        and out.loc[out.witness1.lt(0), "ranked"].eq(1).all(),
        "同群见证与可估计相关性不匹配",
    )
    out["not_estimable"] = out.witness1.lt(0)
    require(
        not ((out.j == out.witness1) | (out.j == out.witness2)).any(),
        "本人被当作验证者",
    )
    return out


def index(days, k):
    return np.asarray(days, dtype=np.int64) * 323 + np.asarray(k, dtype=np.int64)


def has_values(values, x):
    if not len(values):
        return np.zeros_like(x, dtype=bool)
    ix = np.searchsorted(values, x)
    return (ix < len(values)) & (values[np.minimum(ix, len(values) - 1)] == x)


def apply(a, z, name):
    folder = ms.DIR / name
    stats = json.loads((folder / "stats.json").read_bytes())
    for k, v in stats["digest"].items():
        require(digest(folder / k) == v, "第三方名单变化 " + name)
    c = pd.read_parquet(folder / "coverage.parquet")
    c = c[c.covered].copy()
    c["time"] = c.trade_date.map(a.p.pos)
    require(c.time.notna().all(), "名单日期超出交易日")
    covered = np.unique(index(c.time, c.k))
    raw = pd.read_parquet(
        folder / "members.parquet", columns=["trade_date", "k", "con_code"]
    )
    tic = raw.con_code.map(a.p.col).fillna(-1).to_numpy(np.int64)
    dates = raw.trade_date.map(a.p.pos)
    require(dates.notna().all() and (tic >= 0).any(), "成分日期错位或空")
    size = len(a.p.codes)
    keys = index(dates, raw.k)
    valid = tic >= 0
    universe = np.unique(keys[valid] * size + tic[valid])
    results = {}
    for lag in LAGS:
        previous = z.t.to_numpy() - lag
        require((previous >= 0).all(), "前窗越界")
        key = index(previous, z.k)
        check = has_values(covered, key)
        matches = []
        for role in ["j", "witness1", "witness2"]:
            ids = z[role].to_numpy(np.int64)
            ok = check & (ids >= 0) & has_values(universe, key * size + ids)
            matches.append(ok)
        item, first, second = matches
        results[f"{name}{lag}"] = (
            check.astype(np.uint8) + 2 * item + 4 * first + 8 * second
        )
        if lag == 1:
            print(
                name,
                len(universe),
                check.sum(),
                item.sum(),
                (item & (first | second)).sum(),
                flush=True,
            )
    return results


def stats(z, sources, lag):
    names = list(sources)
    check = np.stack([z[f"{k}{lag}"].to_numpy(np.uint8) for k in names])
    usable = (check & 1) != 0
    named = (check & 2) != 0
    first = (check & 4) != 0
    second = (check & 8) != 0
    cross = named & (first | second)
    regular = usable.copy()
    if "kpl" in names:
        regular[names.index("kpl")] = False
    return dict(
        covered=regular.any(axis=0),
        heard=usable.any(axis=0),
        company=named.any(axis=0),
        peers=(first | second).any(axis=0),
        together=cross.any(axis=0),
        both=(first & second & named).any(axis=0),
        votes=named.sum(axis=0),
        member_conflict=regular.any(axis=0) & ~named.any(axis=0),
        primary_votes=(named & regular).sum(axis=0),
        sources_available=regular.sum(axis=0),
    )


def assemble(a, q, sources):
    begin = perf_counter()
    z = attach(q)
    for k in sources:
        for name, values in apply(a, z, k).items():
            z[name] = values
    codes = np.asarray([*a.p.codes, ""])
    z["day"] = np.asarray(a.p.days)[z.t]
    for name, idx in [
        ("code", "j"),
        ("first_peer", "witness1"),
        ("second_peer", "witness2"),
    ]:
        z[name] = codes[z[idx].to_numpy(np.int64)]
    z["concept"] = z.k.map(ms.themes().set_index("k").name)
    z["kind"] = np.select(
        [z.ranked.eq(1) & z.clear.eq(1), z.ranked.eq(1)],
        ["两项均有", "财报及一般同群"],
        default="强联动覆盖",
    )
    summary = []
    for lag in LAGS:
        features = stats(z, sources, lag)
        d = z[["day", "kind"]].copy()
        for key, v in features.items():
            d[key] = v
        d["candidates"] = 1
        d["year"] = d.day.str[:4]
        result = d.drop(columns=["day"]).groupby(["year", "kind"]).sum().reset_index()
        summary.append(result.assign(lag=lag))
    folder = DIR / ("_".join(sources))
    table(folder / "evidence.parquet", z)
    table(folder / "annual.csv", pd.concat(summary, ignore_index=True))
    dump(
        folder / "evidence.json",
        dict(
            sources=sources,
            rows=len(z),
            sha=digest(folder / "evidence.parquet"),
            options=digest(cohorts.root() / "options.parquet"),
        ),
    )
    print("check", len(z), round(perf_counter() - begin, 1), flush=True)
    return z


def trials(q, z, sources, lag):
    f = stats(z, sources, lag)

    def fill(flag):
        vector = np.zeros(len(q), bool)
        vector[z.position] = flag
        return vector

    x = {name: fill(values) for name, values in f.items() if values.dtype == bool}
    full = q.k.ge(0).to_numpy()
    verified = q.ranked.eq(1).to_numpy()
    company = x["company"]
    peers = x["peers"]
    together = x["together"]
    absent = ~x["covered"]
    yield "基线", full, None
    yield "可核时要求公司", full & (absent | company), None
    yield "可核时要求公司及同伴", full & (absent | together), None
    yield "无分项时要求公司", full & (verified | absent | company), None
    yield "无分项时要求公司或同伴", full & (verified | absent | company | peers), None
    yield "无分项时要求共同列名", full & (verified | absent | together), None
    yield "优先列名公司", full, company
    yield "优先共同列名", full, together
    yield "优先有分项或共同列名", full, verified | together
    yield "只取列名公司", full & company, None
    yield "只取公司及同伴", full & together, None
    yield "只取两表以上列名", full & fill(f["votes"] >= 2), None
    yield "只取能核对但未列名", full & x["member_conflict"], None
    yield (
        "只取两表均未列名",
        full & x["member_conflict"] & fill(f["sources_available"] >= 2),
        None,
    )
    for k in sources:
        hit = fill((z[f"{k}{lag}"].to_numpy(np.uint8) & 2) > 0)
        yield k + "命中", full & hit, None
        yield k + "优先", full, hit


def test(a, q, z, sources):
    cases = []
    outputs = []
    _, s = counter.context(a, q)
    lab = counter.Laboratory(a, q)
    folder = DIR / ("_".join(sources))
    identity = None
    with patch.object(cohorts, "root", lambda: folder):
        for lag in LAGS:
            for label, allowed, prefer in trials(q, z, sources, lag):
                item = next(counter.effects(q, len(a.names) - 1))
                item.id = len(cases)
                item.case = f"{label}_{lag}"
                item.family = label
                item.eligible &= allowed[:, None]
                chosen, theme = counter.choose(s, item)
                if prefer is not None:
                    item.eligible &= prefer[:, None]
                    better, names = counter.choose(s, item)
                    hit = better >= 0
                    chosen[hit] = better[hit]
                    theme[hit] = names[hit]
                if identity is None:
                    identity = chosen.copy()
                # 所有备选均来自原股票池，绝不能利用次日开盘可成交性。
                cases.append(
                    dict(
                        id=item.id,
                        case=item.case,
                        lag=lag,
                        candidates=int(allowed.sum()),
                        changed=int((identity != chosen).sum()),
                    )
                )
                if (chosen >= 0).any():
                    rows = lab.run(item, (chosen, theme), (2022, 2025, 2026), True)
                    outputs.extend([r.assign(lag=lag) for r in rows])
                if not item.id % 10:
                    print(lag, item.id, label, flush=True)
    summary = pd.concat(outputs, ignore_index=True)
    origin = pd.read_csv(cohorts.root() / "results.csv", float_precision="round_trip")
    base = origin[origin.id.eq(0)]
    ref = summary[summary.family.eq("基线")].merge(
        base, on=["begin", "algo"], suffixes=("", "_base")
    )
    require(
        len(ref) == len(counter.STRATEGIES) * len(LAGS) * 3
        and all(
            np.allclose(ref[k], ref[k + "_base"], rtol=1.0e-10, atol=1.0e-10)
            for k in ["n", "w", "equity", "dd"]
        ),
        "第三方旁证设置修改了基线",
    )
    table(folder / "comparison.csv", summary)
    table(folder / "changes.csv", pd.DataFrame(cases))
    print("external controls", len(cases), len(summary), flush=True)


def main():
    c = argparse.ArgumentParser()
    c.add_argument("--sources", nargs="+", choices=SOURCES, default=SOURCES)
    c.add_argument("--skip", action="store_true")
    opt = c.parse_args()
    init()
    with bg.active("lagged"):
        a = cohorts.augment(bg.sources("lagged"))
        q = cohorts.read(a)
        z = assemble(a, q, opt.sources)
        if not opt.skip:
            test(a, q, z, opt.sources)


if __name__ == "__main__":
    main()
