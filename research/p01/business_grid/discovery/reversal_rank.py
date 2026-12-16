"""按预先指定的起点与邻近窗口得分挑选反弹组合，再看后段表现。"""

import argparse
from time import perf_counter
from numba import njit, prange
import numpy as np
import pandas as pd
from . import (
    line_neighbors as ln,
    nested,
    pair_select as ps,
    reversal_cross as rc,
    signal_history as sh,
    utility,
)
from .common import init, table, digest, dump
from ..settings import require

DIR = rc.DIR / "selection"
AXES = ["definition", "gate", "yes", "no"]
FOCUS = np.array([5, 673, 678], np.int32)
METHODS = ("joint", "middle", "earliest")


@njit(cache=True, parallel=True)
def stable(x, neighbors):
    ans = np.empty_like(x)
    for i in prange(len(x)):
        for j in range(x.shape[1]):
            a = x[i, j]
            if a <= ln.VALID:
                ans[i, j] = ln.INVALID
                continue
            count = 0
            total = sq = 0.0
            for k in neighbors[i]:
                if k >= 0:
                    b = max(-10.0, x[k, j]) - a
                    count += 1
                    total += b
                    sq += b * b
            for k in neighbors[j]:
                if k >= 0:
                    b = max(-10.0, x[i, k]) - a
                    count += 1
                    total += b
                    sq += b * b
            score = total / count if count > 0 else 0.0
            sd = np.sqrt(max(0.0, sq / count - score * score)) if count > 0 else 0.0
            ans[i, j] = a + 0.5 * (score - sd)
    return ans


def states(root, tag, d, g):
    n = rc.N
    for risk in rc.RISK:
        raw, a, b = rc.read(rc.positions(root, tag, g, d, risk))
        require(
            len(a) == len(b) == n and raw.shape[0] == len(rc.pc.SAMPLES[tag][1]),
            "数据形状错误",
        )
        yield risk, raw, a, b


def selection(root, tag, d, g, adj, reference):
    n = rc.N
    use = tag == "recent"
    values = None
    worst = None
    for risk, raw, a, b in states(root, tag, d, g):
        scores = ps.scores(raw)
        avg = scores.mean(0)
        avg[(scores <= ln.VALID).any(0)] = ln.INVALID
        y = avg[a[:, None], b]
        if risk == 1:
            values = y.copy()
        else:
            values += y
        if risk == 2:
            middle = y
            initial = scores[0, a[:, None], b]
        if use:
            gaps = scores - reference[:, None, None]
            low = gaps.min(0)[a[:, None], b]
            worst = low if worst is None else np.minimum(worst, low)
            if risk == 2:
                margin = low.copy()
    values /= 3
    values[values <= ln.VALID] = ln.INVALID
    allrows = []
    for definition, score in zip(METHODS, (values, middle, initial), strict=True):
        for style, evals in (("plain", score), ("stable", stable(score, adj))):
            for group, rows in [("all", None), *((f"fixed{m}", m) for m in FOCUS)]:
                if rows is None:
                    index = int(np.argmax(evals))
                    y, z = divmod(index, n)
                else:
                    y = int(np.argmax(evals[:, rows]))
                    z = int(rows)
                require(evals[y, z] > ln.VALID, "组合无法选择")
                allrows.append(
                    dict(
                        definition=d,
                        gate=g,
                        method=definition,
                        group=group,
                        train=tag,
                        style=style,
                        yes=y,
                        no=z,
                        metric=evals[y, z],
                        raw=score[y, z],
                    )
                )
    quality = None
    if use:
        quality = dict(
            definition=d,
            gate=g,
            size=initial.size,
            profitable_score=int((initial > reference[0]).sum()),
            all5=int((margin > 0).sum()),
            all15=int((worst > 0).sum()),
        )
        for name, score in (("margin", margin), ("worst", worst)):
            y, z = divmod(int(np.argmax(score)), n)
            allrows.append(
                dict(
                    definition=d,
                    gate=g,
                    method=name,
                    group="all",
                    train=tag,
                    style="plain",
                    yes=y,
                    no=z,
                    metric=score[y, z],
                    raw=initial[y, z],
                )
            )
    return allrows, quality


def coordinates(orders):
    picked = pd.DataFrame(orders)
    by = ["train", "method", "style", "group"]
    picked = picked.sort_values(
        by + ["metric"] + AXES,
        ascending=[True] * len(by) + [False] + [True] * len(AXES),
    )
    picked["rank"] = picked.groupby(by).cumcount() + 1
    within = by + ["definition"]
    picked["within"] = picked.groupby(within).cumcount() + 1
    return picked


def cases(rows, adj):
    base = []
    for d in (0, 1):
        for g in range(len(rc.GATES)):
            for i in FOCUS:
                for j in FOCUS:
                    base.append((d, g, i, j))
    frame = (
        pd.concat([pd.DataFrame(base, columns=AXES), rows[AXES]], ignore_index=True)
        .drop_duplicates()
        .reset_index(drop=True)
    )
    update = []
    for idx, q in enumerate(frame.itertuples(index=False)):
        d, g, i, j = q
        others = [(k, j) for k in adj[i] if k >= 0] + [(i, k) for k in adj[j] if k >= 0]
        for m, n in others:
            update.append((idx, d, g, m, n))
    changes = pd.DataFrame(update, columns=["origin", *AXES])
    ids = (
        pd.concat([frame, changes[AXES]], ignore_index=True)
        .drop_duplicates()
        .reset_index(drop=True)
        .rename_axis("id")
        .reset_index()
    )
    ids["main"] = ids.id < len(frame)
    changes = changes.merge(ids, on=AXES, validate="many_to_one")[["origin", "id"]]
    return ids, changes


def evaluate(root, ids):
    metrics = []
    for (d, g), section in ids.groupby(["definition", "gate"]):
        i = section.yes.to_numpy()
        j = section.no.to_numpy()
        for tag, (_, years, _) in rc.pc.SAMPLES.items():
            for risk, raw, a, b in states(root, tag, d, g):
                selected = raw[:, a[i], b[j]].reshape(-1)
                df = pd.DataFrame({f: selected[f] for f in rc.pc.DTYPE.names})
                df["risk"] = risk
                df["sample"] = tag
                df["begin"] = np.repeat(years, len(section))
                df["id"] = np.tile(section.id, len(years))
                metrics.append(df)
    results = utility.annotate(pd.concat(metrics, ignore_index=True))
    results["win"] = results.w / results.n.replace(0, np.nan)
    require(
        len(results) == len(ids) * 36
        and not results.duplicated(["risk", "sample", "begin", "id"]).any(),
        "坐标组合不完整",
    )
    return results


def confirm(results, choices, near):
    for tag in rc.pc.SAMPLES:
        main = results[results["sample"] == tag]
        x = main.pivot(
            index="id", columns=["risk", "begin"], values="combined"
        ).sort_index(axis=1)
        simple = x.loc[:, 2].iloc[:, 0]
        for name, series in [
            ("joint", x.mean(axis=1)),
            ("middle", x.loc[:, 2].mean(axis=1)),
            ("earliest", simple),
        ]:
            check = choices[(choices.train == tag) & (choices.method == name)]
            central = series.loc[check.id].to_numpy()
            require(np.allclose(check.raw, central, atol=1e-8), "原得分错误")
            vals = near.assign(score=series.loc[near.id].clip(-10).to_numpy())
            h = vals.groupby("origin").score
            mean = h.mean()
            level = mean - h.std(ddof=0)
            expected = np.where(
                check["style"] == "plain",
                central,
                0.5 * (central + level.loc[check.id].to_numpy()),
            )
            require(
                np.allclose(expected, check.metric, atol=1.0e-7, rtol=1.0e-8),
                "邻域优选复算不符",
            )


def reports(rows, results):
    out = []
    for tag in rc.pc.SAMPLES:
        test = rows[rows.train == tag]
        values = results[
            (results.risk == 2)
            & results["sample"].eq("recent")
            & results.begin.eq(2025 if tag == "formation" else 2022)
        ]
        out.append(test.merge(values, on="id", validate="many_to_one"))
    table0 = pd.concat(out, ignore_index=True)
    require(len(table0) == len(rows), "后期分段转接失败")
    return table0


def main():
    init()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--until", type=int, default=2026)
    opt = parser.parse_args()
    require(opt.until in (2021, 2026), "分段参数无效")
    tic = perf_counter()
    base = rc.DIR / "all"
    roots = [base / ("summary_" + s) for s in ("past", "recent")]
    menu = pd.read_csv(nested.read(roots[0], "menu.csv"))
    adj = ln.windows(menu)
    if opt.until == 2026:
        require(
            menu.equals(pd.read_csv(nested.read(roots[1], "menu.csv"))),
            "早晚窗口不对应",
        )
    x = pd.read_csv(sh.rl.guarded.DIR / "fixed/controls.csv")
    benchmark = utility.annotate(
        x[x.algo.eq("online")].sort_values("begin")
    ).combined.to_numpy()
    rows = []
    counts = []
    for tag in rc.pc.SAMPLES:
        if opt.until == 2021 and tag != "past":
            break
        for d in (0, 1):
            for g in range(len(rc.GATES)):
                tests, stats = selection(base, tag, d, g, adj, benchmark)
                rows.extend(tests)
                if stats:
                    counts.append(stats)
                print(tag, d, g, len(rows), round(perf_counter() - tic, 1), flush=True)
    leaders = coordinates(rows)
    if opt.until == 2021:
        table(DIR / "early.csv", leaders)
        return
    if (DIR / "early.csv").exists():
        ref = pd.read_csv(DIR / "early.csv")
        actual = leaders[leaders.train.eq("past")]
        require(
            np.array_equal(ref[AXES], actual[AXES])
            and np.allclose(ref.metric, actual.metric),
            "看后期后早期选择变动",
        )
    ids, edges = cases(leaders, adj)
    leaders = leaders.merge(ids, on=AXES, validate="many_to_one")
    results = evaluate(base, ids)
    confirm(results, leaders, edges)
    output = reports(leaders, results)
    table(DIR / "ids.csv", ids)
    table(DIR / "neighbors.csv", edges)
    table(DIR / "leaders.csv", leaders)
    table(DIR / "counts.csv", pd.DataFrame(counts))
    table(DIR / "performance.parquet", results)
    table(DIR / "transfer.csv", output)
    names = (
        "ids.csv",
        "neighbors.csv",
        "leaders.csv",
        "counts.csv",
        "performance.parquet",
        "transfer.csv",
    )
    dump(
        DIR / "audit.json",
        dict(
            methods=len(leaders),
            ids=len(ids),
            reviews=len(results),
            source=digest(__file__),
            files={k: digest(DIR / k) for k in names},
        ),
    )
    print(
        output[
            output["rank"].eq(1) & output.group.eq("all") & output.method.eq("joint")
        ][["train", "style", *AXES, "n", "w", "win", "equity", "dd", "combined"]]
        .round(3)
        .to_string(index=False),
        flush=True,
    )


if __name__ == "__main__":
    main()
