"""同一个交易日的短暂穿价联合失效。覆盖委托落空后新产生的交易，禁止固定原交易列表扣收益。"""

from itertools import product
from types import SimpleNamespace

PIN = "cc7d784b39c1d68ff3191d9922babb8e52750f09813bbf386cee42a1c2260adb"
S = "half_steady"


def simulate(design, start, failures, previous=None):
    """给定可执行路径和已经揭示的失效日。失败当日原委托、此前逐日账户必须完全相同。"""
    import numpy as np

    b, rule, _ = design[1]
    shocks = np.zeros((len(b.days), 3))
    for day, side in failures:
        shocks[b.days.searchsorted(day), side] = 1
    f = b.run(start, rule, shock=shocks)
    if previous is not None:
        day, side = failures[-1]
        pos = b.days.searchsorted(day) - b.days.searchsorted(start)
        assert np.array_equal(f[:pos], previous[:pos])
        meta = [13, 14, 15 if side == 0 else 19]
        assert np.array_equal(f[pos, meta], previous[pos, meta])
        fill = 10 if side == 0 else 3
        assert previous[pos, fill] and not f[pos, fill]
        if side == 2:
            assert f[pos, 11] and f[pos, 6]
    assert (f[:, 3] * f[:, 10]).sum() == 0
    return f


def metrics(v, prefix):
    return {prefix + "_" + k: v[k] for k in ("n", "w", "win", "gain", "dd")}


def vulnerable(design, tx, start, after, span, cache):
    """从上个分歧日以后找第一个可能受压的买单或卖单。分钟信息只用于委托后的成交判断。"""
    import numpy as np

    from research.auction_v4_20261219.guarded import COLUMNS
    from research.auction_v4_20261219.penetration import iter_fills

    a = design[1][0]
    k = a.days.searchsorted(start)
    for i in np.flatnonzero((tx[:, 3] > 0) | (tx[:, 10] > 0)):
        day = int(a.days[k + i])
        if day <= after:
            continue
        frame = tx[i]
        ticket = (day, *frame[[13, 14, 15, 17, 19, 20]])
        if ticket not in cache:
            mark = SimpleNamespace(**dict(zip(COLUMNS, frame, strict=True)))
            (info,) = tuple(iter_fills(a, day, mark))
            assert info["slot"] in (0, 2)
            cache[ticket] = info
        v = cache[ticket]
        if not v["opening"] and 0 <= v["bars"] < span:
            return v
    return None


def paired(policies, start, span):
    """逐路径只在观察到下一次可能失败时分叉，最后才把无影响日期补为两个等价结果。"""
    import numpy as np
    import pandas as pd

    from research.auction_v4_20261219.resilience import quick

    refs = {}
    paths = []
    cache = {}
    init = {tag: simulate(b, start, ()) for tag, b in policies.items()}
    empty = dict.fromkeys(policies, ())

    def visit(prev, tx, failed, chosen):
        next_fills = {}
        for name in tx:
            item = vulnerable(policies[name], tx[name], start, prev, span, cache)
            if item is not None:
                next_fills[name] = item
        if not next_fills:
            metrics_all = {}
            for name, f in tx.items():
                metrics_all.update(metrics(quick(f), name))
            paths.append((chosen, metrics_all))
            return
        day = min(k["day"] for k in next_fills.values())
        assert day > prev
        visit(day, tx, failed, {**chosen, day: 0})
        new = tx.copy()
        shocks = failed.copy()
        for name, item in next_fills.items():
            if item["day"] != day:
                continue
            sig = (name, day, item["code"], item["slot"], item["signal"], item["limit"])
            refs[sig] = dict(span=span, tag=name, **item)
            shocks[name] = failed[name] + ((day, item["slot"]),)
            new[name] = simulate(policies[name], start, shocks[name], tx[name])
        visit(day, new, shocks, {**chosen, day: 1})

    visit(0, init, empty, {})
    dates = sorted({d for plan, _ in paths for d in plan})
    assert len(dates) < 18
    n = len(dates)
    out = []
    for plan, values in paths:
        unused = [d for d in dates if d not in plan]
        for rep in product((0, 1), repeat=len(unused)):
            code = {**plan, **dict(zip(unused, rep, strict=True))}
            skipped = [d for d in dates if code[d]]
            mask = sum(code[d] << i for i, d in enumerate(dates))
            out.append(
                dict(
                    span=span,
                    dates=n,
                    mask=mask,
                    failed=len(skipped),
                    missed="|".join(map(str, skipped)),
                    **values,
                )
            )
    all_scenes = pd.DataFrame(out).sort_values("mask")
    assert len(all_scenes) == 2**n and all_scenes["mask"].is_unique
    assert all_scenes.failed.max() == n
    for k in ("n", "w", "win", "gain", "dd"):
        np.testing.assert_array_equal(all_scenes["s_" + k], all_scenes["h_" + k])
    probs = []
    for p in (0.0, 0.01, 0.02, 0.05, 0.10, 0.25, 0.50, 1.0):
        weights = (p**all_scenes.failed) * ((1 - p) ** (n - all_scenes.failed))
        assert abs(weights.sum() - 1) < 1e-12
        for tag, bench in [("x", "h"), ("x", "v"), ("h", "v")]:
            a, b = (all_scenes[t + "_gain"] + 1 for t in (tag, bench))
            higher = a > b + 1e-10
            safer = all_scenes[tag + "_dd"] <= all_scenes[bench + "_dd"] + 1e-10
            wins = all_scenes[tag + "_win"] >= all_scenes[bench + "_win"] - 1e-10
            probs.append(
                dict(
                    span=span,
                    miss_rate=p,
                    tag=tag,
                    bench=bench,
                    gain=a @ weights - 1,
                    base=b @ weights - 1,
                    relative=(a @ weights) / (b @ weights) - 1,
                    log_relative=np.log(a / b) @ weights,
                    better=higher @ weights,
                    tie=(abs(a - b) < 1e-10) @ weights,
                    all_three=(higher & safer & wins) @ weights,
                )
            )
    return [pd.DataFrame(list(refs.values())), all_scenes, pd.DataFrame(probs)]


def singles(choices, start):
    """所有日期共同试一次新增失败或卖单失败。没有成交的日期两侧都是原路径。"""
    import numpy as np
    import pandas as pd

    from research.auction_v4_20261219.resilience import quick

    days = choices["v"][1][0].days
    dx = days[days >= start]
    initial = {tag: simulate(b, start, ()) for tag, b in choices.items()}
    out = []
    totals = []
    for side, key in ((0, "buy"), (2, "sell")):
        k = 10 if not side else 3
        involved = np.array([f[:, k] for f in initial.values()]).any(axis=0)
        for t in np.flatnonzero(involved):
            day = int(dx[t])
            result = dict(start=start, side=key, day=day)
            for tag, b in choices.items():
                orig = initial[tag]
                present = bool(orig[t, k])
                new = simulate(b, start, ((day, side),), orig) if present else orig
                result[tag + "_hit"] = present
                result.update(metrics(quick(new), tag))
            out.append(result)
    faults = pd.DataFrame(out)
    for side, g in faults.groupby("side", sort=False):
        for tag, benchmark in [
            ("x", "h"),
            ("x", "s"),
            ("x", "l"),
            ("x", "y"),
            ("x", "v"),
            ("h", "v"),
            ("s", "v"),
            ("s", "h"),
        ]:
            z = g[g[tag + "_hit"] | g[benchmark + "_hit"]]
            r = (1 + z[tag + "_gain"]) / (1 + z[benchmark + "_gain"]) - 1
            orig = initial[tag][-1, 0] / initial[benchmark][-1, 0] - 1
            totals.append(
                dict(
                    start=start,
                    side=side,
                    tag=tag,
                    bench=benchmark,
                    days=len(dx),
                    count=len(z),
                    baseline=orig,
                    better=sum(r > 1e-10),
                    worse=sum(r < -1e-10),
                    min=r.min(),
                    min_day=z.loc[r.idxmin(), "day"],
                    max=r.max(),
                    max_day=z.loc[r.idxmax(), "day"],
                )
            )
    return faults, pd.DataFrame(totals)


def prefix(a, q):
    import numpy as np
    import pandas as pd

    from .accounts import MAIN
    from .anchored import short

    out = []
    b, r, _ = q[S][1]
    for mode in ("matched", "direct"):
        first = a.days.searchsorted(MAIN)
        full = b.run(MAIN, r, mode)
        n = 0
        for t in range(first, len(a.days)):
            f = short(q[S], t + 1)[1][0].run(MAIN, r, mode)
            assert np.array_equal(f, full[: len(f)])
            n += len(f)
        out.append(dict(tag=S, mode=mode, prefixes=len(full), rows=n, error=0))
    return pd.DataFrame(out)


def verify(cases, items, q, start):
    """用非递归的逐日失效重放复核每一组组合，并计算条件期望差为零的假设失效率。"""
    import numpy as np
    from numpy.polynomial import Polynomial

    from research.auction_v4_20261219.resilience import quick
    from .prices import master, name_at

    names = master()["names"]
    cache = {}
    for span, g in cases.groupby("span"):
        src = items[items.span == span]
        dates = sorted(src.day.unique())
        assert len(g) == 2 ** len(dates)
        for row in g.itertuples():
            missed = {int(d) for d in dates if (row.mask >> dates.index(d)) & 1}
            assert "|".join(map(str, sorted(missed))) == row.missed
            for tag, design in q.items():
                a, rule, _ = design[1]
                initial = a.run(start, rule)
                tx = initial
                offset = a.days.searchsorted(start)
                shocks = np.zeros((len(a.days), 3))
                for d in sorted(missed):
                    t = a.days.searchsorted(d)
                    v = tx[t - offset]
                    if not (v[10] or v[3]):
                        continue
                    info = vulnerable(
                        design, tx[t - offset : t - offset + 1], int(d), 0, span, cache
                    )
                    if info is not None:
                        assert info["day"] == d
                        shocks[t, info["slot"]] = 1
                        tx = a.run(start, rule, shock=shocks)
                stats = quick(tx)
                for k in ("w", "n", "dd", "win", "gain"):
                    assert abs(stats[k] - getattr(row, tag + "_" + k)) < 1e-11
                if (
                    tag == "x"
                    and len(missed) == 1
                    and span == 5
                    and not (src[(src.day.isin(missed)) & (src.tag == "h")].shape[0])
                ):
                    for i in np.flatnonzero(tx[:, 10]):
                        day = int(a.days[i + offset])
                        if day > min(missed) and not initial[i, 10]:
                            code = a.x.stocks[abs(int(tx[i, 13]))]
                            print(
                                "仅漏",
                                row.missed,
                                "后续买入",
                                day,
                                name_at(names, code, day),
                                code,
                            )
        diff = g.x_gain - g.h_gain
        n = len(dates)
        # 每个子集按独立同概率假设加权。对所有失效个数收集收益差系数再验根。
        poly = sum(
            Polynomial([0.0, 1.0]) ** int(i)
            * Polynomial([1.0, -1.0]) ** (n - int(i))
            * w
            for i, w in diff.groupby(g.failed).sum().items()
        )
        roots = [
            v.real for v in poly.roots() if abs(v.imag) < 1e-10 and 0 <= v.real <= 1
        ]
        for p in roots:
            assert abs((diff * p**g.failed * (1 - p) ** (n - g.failed)).sum()) < 1e-10
        own = set(src[src.tag == "x"].day) - set(src[src.tag == "h"].day)
        assert (
            diff.lt(0).values
            == np.array([any(str(d) in seen for d in own) for seen in g.missed])
        ).all()
        print(span, "栏，单独受压日", sorted(map(int, own)), "等期望终值失效率", roots)


def build():
    import numpy as np
    import pandas as pd

    from research.auction_v4_20261219.config import DIRECT, filehash
    from research.auction_v4_20261219.single import strategies

    from .accounts import MAIN, ROOT, V, H, X, L, Y, init
    from .smooth import add

    assert filehash(ROOT / "EXECUTION_PLAN.md") == PIN
    a, q = init()
    q["steady"] = (a, strategies(a, MAIN)["steady"])
    add(a, q)
    core = {"v": q[V], "h": q[H], "x": q[X], "s": q[S]}
    names = dict(v=V, h=H, x=X, s=S)
    first = a.days.searchsorted(DIRECT)
    # 近期区间在所有原首名日期上，两套方案委托与倍率均相同，包含原来受持仓约束的机会。
    j = np.arange(first, len(a.days))
    use = j[a.p[j, 0] != 0]
    np.testing.assert_array_equal(q[S][1][0].p[use], q[H][1][0].p[use])
    assert tuple(q[H][1][1]) == tuple(q[S][1][1])
    assert len(use) == 64
    interest = [paired(core, DIRECT, n) for n in (3, 5)]
    items, cases, probs = (
        pd.concat(parts, ignore_index=True) for parts in zip(*interest, strict=True)
    )
    verify(cases, items, core, DIRECT)
    depth = pd.read_csv(ROOT / "results/depth.csv")
    cols = ["n", "w", "win", "gain", "dd"]
    for n, grp in cases.groupby("span"):
        for code, tag in names.items():
            for i, scene in [(0, "plain"), (-1, ("three" if n == 3 else "five"))]:
                old = depth[
                    (depth.start == DIRECT)
                    & (depth.tag == tag)
                    & (depth.scene == scene)
                ]
                assert len(old) == 1
                np.testing.assert_allclose(
                    old[cols].values[0],
                    grp.iloc[i][[code + "_" + k for k in cols]].to_numpy(float),
                    rtol=1e-10,
                    atol=1e-10,
                )
    single = [singles(dict(**core, y=q[Y], l=q[L]), s) for s in (MAIN, DIRECT)]
    faults, total = (
        pd.concat(parts, ignore_index=True) for parts in zip(*single, strict=True)
    )
    return dict(
        items=items,
        scenes=cases,
        probability=probs,
        daily=faults,
        summary=total,
        prefix=prefix(a, q),
    )


if __name__ == "__main__":
    from .isolated import run

    run("joint", "joint", build)
