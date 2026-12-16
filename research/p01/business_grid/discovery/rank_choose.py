"""在全部 197,640 条观察记录中，只使用当时收盘可取得的成绩。"""

import argparse
from itertools import product
from time import perf_counter
import numpy as np
import pandas as pd
from numba import njit, prange

from . import (
    bank,
    guarded,
    nested,
    period_bank as pb,
    rank_exposure as exp,
    rank_records as rec,
    rank_train as tr,
    regime as rg,
    single_rank as sr,
    utility,
)
from .common import init, dump, table, digest
from ..settings import require

DIR = tr.DIR / "selection"
TIMES = nested.TIMES


def metadata():
    q = pd.read_csv(nested.read(rec.DIR, "methods.csv"))
    s = pd.read_csv(nested.read(nested.DIR / "recent", "pool.csv"))
    r = pd.read_csv(nested.read(rg.DIR / "recent", "layout.csv")).assign(kind="R")
    z = pd.concat([s, r], ignore_index=True)
    cols = ["kind", "id", *tr.AXES]
    labels = z[cols].rename(columns={"id": "policy_id"})
    out = q.merge(
        labels, how="left", on=["kind", "policy_id", "gate"], validate="one_to_one"
    )
    require(
        len(out) == len(q) and out.window.notna().all() and out.plan.equals(q.plan),
        "方法无法对应",
    )
    return out


def axes(q):
    groups = []
    for name, part in q.groupby("kind", sort=False):
        dims = [v for v in tr.AXES if part[v].nunique() > 1]
        tags = []
        for col in dims:
            key = [v for v in dims if v != col]
            code = (
                part.groupby(key, sort=False, dropna=False).ngroup().to_numpy(np.int32)
            )
            tags.append((col, code))
        groups.append((name, part.index.to_numpy(), tags))
    return groups


def values(grades):
    # 原四列顺序为两年、近一年、四年、至今。
    subset = grades[:, :, :3]
    return np.stack(
        [subset.mean(axis=-1), subset.min(axis=-1), grades[:, :, 0], grades[:, :, 3]],
        axis=-1,
    ).transpose(1, 0, 2)


def nearby(grades, groups):
    out = np.zeros_like(grades)
    for _, idx, tags in groups:
        x = pd.DataFrame(grades[idx].reshape(len(idx), -1))
        for _, labels in tags:
            out[idx] += (
                x.groupby(labels, sort=False)
                .transform("median")
                .to_numpy()
                .reshape(len(idx), *grades.shape[1:])
            )
        out[idx] /= len(tags)
    return out


def independent(q, selected, raw, direct):
    total = 0
    for kind, part in q.groupby("kind", sort=False):
        dims = [d for d in tr.AXES if part[d].nunique() > 1]
        ids = np.column_stack([pd.factorize(part[d])[0] for d in dims])
        focus = np.intersect1d(selected, part.index)
        for i in focus:
            target = ids[part.index.get_loc(i)]
            diff = ids != target
            count = diff.sum(axis=1)
            med = []
            for j in range(len(dims)):
                sub = (count - diff[:, j]) == 0
                z = raw[part.index.to_numpy()[sub]].reshape(sub.sum(), -1)
                med.append(pd.DataFrame(z).median(axis=0).to_numpy())
            reference = np.mean(med, axis=0)
            require(
                np.allclose(
                    direct[i].ravel(), reference, rtol=1e-10, atol=1e-10, equal_nan=True
                ),
                "直接枚举邻域统计差异",
            )
            total += 1
    return total


def select(q, raw, local):
    rows = []
    kinds = q.kind.to_numpy()
    # 不给缺失的真实记录分配获选资格，包括全邻域比重的试验。
    for weight in (0.5, 0.0, 1.0):
        if weight == 0:
            scores = raw.copy()
        else:
            scores = (1 - weight) * raw + weight * local
        valid = np.isfinite(raw) & np.isfinite(scores)
        grades = np.where(valid, np.round(scores, 12), -np.inf)
        top = []
        for fam in tr.FAMILY:
            ok = valid if fam == "SCR" else (valid & (kinds == fam)[:, None, None])
            x = grades if fam == "SCR" else np.where(ok, grades, -np.inf)
            arg = np.argmax(x, axis=0)
            best = np.max(x, axis=0)
            ties = (x == best[None]).sum(axis=0)
            top.append((fam, arg, best, ok.sum(axis=0), ties))
        for race, (key, style), (fam, arg, best, coverage, ties) in product(
            tr.RACES, enumerate(tr.METHODS), top
        ):
            score = max(best[v, key] for v in race)
            require(np.isfinite(score), "无可选策略")
            row, version = min(
                (int(arg[v, key]), v) for v in race if best[v, key] == score
            )
            rows.append(
                dict(
                    selector=len(rows),
                    race="+".join(tr.VERSIONS[i] for i in race),
                    method=style,
                    source=fam,
                    shrink=weight,
                    row=row,
                    version=version,
                    grade=score,
                    direct=raw[row, version, key],
                    near=local[row, version, key],
                    eligible=int(sum(coverage[v, key] for v in race)),
                    ties=int(sum(ties[v, key] for v in race if best[v, key] == score)),
                )
            )
    return pd.DataFrame(rows)


def choose():
    start = perf_counter()
    q = metadata()
    axes0 = axes(q)
    with np.load(nested.read(tr.DIR / "records", "metrics.npz")) as f:
        raw = f["values"]
        days = f["days"]
        signals = f["signal"]
        through = f["cutoff"]
    times = days.searchsorted(signals)
    require(
        np.array_equal(times, nested.boundary(days, "每月"))
        and np.array_equal(np.r_[[str("20211231")], days[times[1:]]], through),
        "决策日漂移",
    )
    rows = []
    for t, first in enumerate(times):
        inputs = values(raw[:, :, t])
        other = nearby(inputs, axes0)
        picks = select(q, inputs, other)
        if t in (0, 12, 24, 36, 48, 59):
            n = independent(q, np.unique(picks.row), inputs, other)
            print(
                t,
                n,
                picks.iloc[0].to_dict(),
                round(perf_counter() - start, 2),
                flush=True,
            )
        rows.append(picks.assign(t=first, signal=days[first], through=through[t]))
    book = pd.concat(rows, ignore_index=True)
    book["plan"] = book.row.map(q.plan)
    models = []
    updates = []
    selected = np.full((book.selector.nunique() * len(TIMES), len(days)), -1, np.int32)
    kind = np.full_like(selected, -1, dtype=np.int8)
    for ident, batch in book.groupby("selector", sort=True):
        for cycle in TIMES:
            idx = len(models)
            anchor = batch.iloc[0]
            models.append(
                dict(
                    model=idx,
                    selector=ident,
                    when=cycle,
                    race=anchor.race,
                    source=anchor.source,
                    method=anchor.method,
                    shrink=anchor.shrink,
                )
            )
            first = nested.boundary(days, cycle)
            last = np.r_[first[1:], len(days)]
            switches = batch.set_index("t").loc[first].reset_index()
            updates.append(switches.assign(model=idx, when=cycle))
            selected[idx, first[0] :] = np.repeat(switches.row, last - first)
            kind[idx, first[0] :] = np.repeat(switches.version, last - first)
    m = pd.DataFrame(models)
    table(DIR / "models.csv", m)
    table(DIR / "pool.csv", q)
    table(DIR / "choices.csv", book)
    table(DIR / "changes.csv", pd.concat(updates, ignore_index=True))
    np.savez_compressed(DIR / "chosen.npz", indices=selected, variant=kind, days=days)
    dump(
        DIR / "audit.json",
        dict(
            count=len(m),
            files={
                x: digest(DIR / x)
                for x in (
                    "models.csv",
                    "pool.csv",
                    "choices.csv",
                    "changes.csv",
                    "chosen.npz",
                )
            },
        ),
    )
    print(len(book), len(m), round(perf_counter() - start, 1), flush=True)


@njit(cache=True, parallel=True)
def apply(selected, versions, orders, flags, keys, numbers, full):
    route = np.full(selected.shape, -1, np.int16)
    high = np.ones(selected.shape, np.bool_)
    for i in prange(len(selected)):
        for t in range(len(selected[i])):
            j = selected[i, t]
            k = versions[i, t]
            if j < 0:
                continue
            group, gate = keys[j]
            x = orders[group, 1 if numbers[k, t] else 0, t]
            if x >= 0 and flags[gate, x, t]:
                route[i, t] = x
            high[i, t] = full[k, t]
    return route, high


def actual():
    q, orders, flags, days = sr.schedules(False)
    q = q[~q.keep_slot]
    meta = pd.read_csv(nested.read(DIR, "pool.csv"), low_memory=False)
    require(np.array_equal(q.plan, meta.plan), "排序表错位")
    with (
        np.load(nested.read(DIR, "chosen.npz")) as f,
        np.load(nested.read(tr.DIR / "records", "metrics.npz")) as z,
    ):
        require(
            np.array_equal(days, f["days"]) and np.array_equal(days, z["days"]),
            "交易日历变化",
        )
        out = apply(
            f["indices"],
            f["variant"],
            orders,
            flags,
            q[["group", "gate"]].to_numpy(np.int32),
            z["ranks"],
            z["weights"],
        )
    return days, *out


def replay():
    timer = perf_counter()
    days, plans, full = actual()
    models = pd.read_csv(nested.read(DIR, "models.csv"))
    base = pd.read_csv(guarded.DIR / "fixed/controls.csv")
    ref = utility.annotate(base[base.algo.eq("online")]).set_index("begin")
    histories = []
    trades = []
    metrics = []
    cases = tr.DIR / "review"
    with pb.assets(False) as b:
        require(np.array_equal(b.dates, days), "日期不符")
        for year in range(2022, 2027):
            start = max(0, b.stamp(str(year) + "0101") - 1)
            tail = len(days)
            nav, n, w = tr.simulate(
                plans, full, b.picks, b.sold, b.opening, b.mark, start, tail
            )
            frame = pd.DataFrame(
                bank.observe(nav, n, w, 0, tail - start), columns=bank.DAILY
            )
            frame[["n", "w"]] = frame[["n", "w"]].astype(int)
            frame["win"] = frame.w / frame.n.replace(0, np.nan)
            model = utility.annotate(pd.concat([models, frame], axis=1)).assign(
                begin=year
            )
            good = model[(model.when != "锁至2024") | (year >= 2025)].copy()
            for col in utility.CHOICES:
                good["delta_" + col] = good[col] - ref.loc[year, col]
            metrics.append(good)
            subset = good[
                (good.selector == 0)
                | (
                    (good["when"] == "每年")
                    & (good.method == "多窗平均")
                    & (good.shrink == 0.5)
                    & (good.source == "SCR")
                )
            ]
            ids = np.unique(
                np.r_[
                    subset.index,
                    good.nlargest(5, "combined").index,
                    good.sample(n=5, random_state=year).index,
                ]
            )
            raw = bank.exposures(plans, b.picks, b.sold, b.opening, b.mark, start, tail)
            standard = pd.DataFrame(
                bank.observe(*raw, 0, tail - start), columns=bank.DAILY
            ).assign(method=models.model, rank=0, begin=year, plan="auto")
            h, o = sr.inspect(b, plans, standard, ids, start, tail)
            for ix in ids:
                x = h[h.id == ix]
                tx = o[o.id == ix]
                independent = exp.independent(
                    x, tx, np.where(full[ix, start:], 1.0, 0.5)
                )
                require(
                    np.allclose(independent.nav, nav[ix], rtol=1e-10, atol=1e-10)
                    and np.array_equal(x.n, n[ix])
                    and np.array_equal(x.w, w[ix]),
                    "逐笔重算不符",
                )
                histories.append(
                    independent.assign(
                        model=ix, begin=year, day=days[start:], n=n[ix], w=w[ix]
                    )
                )
                trades.append(
                    tx.assign(
                        model=ix,
                        quota=np.where(
                            full[ix, days.searchsorted(tx.signal.to_numpy())], 1.0, 0.5
                        ),
                        algo="auto" + str(ix),
                    )
                )
            print(
                year,
                len(good),
                len(ids),
                good.delta_combined.gt(0).sum(),
                good.iloc[0].combined,
                round(perf_counter() - timer, 2),
                flush=True,
            )
    table(cases / "performance.csv", pd.concat(metrics, ignore_index=True))
    table(cases / "orders.parquet", pd.concat(trades, ignore_index=True))
    table(cases / "daily.parquet", pd.concat(histories, ignore_index=True))
    dump(
        cases / "audit.json",
        dict(
            checked=len(histories),
            files={
                k: digest(cases / k)
                for k in ("performance.csv", "orders.parquet", "daily.parquet")
            },
        ),
    )


def main():
    init()
    parser = argparse.ArgumentParser()
    parser.add_argument("task", choices=["select", "replay"])
    opt = parser.parse_args()
    if opt.task == "select":
        choose()
    else:
        replay()


if __name__ == "__main__":
    main()
