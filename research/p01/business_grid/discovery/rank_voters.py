"""将收盘时选名次、分仓和 R 类的观察来源逐一拆开。"""

from itertools import product
import numpy as np
import pandas as pd
from . import (
    bank,
    nested,
    rank_focus as focus,
    rank_nearby as rn,
    rank_proof as proof,
    period_bank as pb,
    utility,
)
from .common import init, dump, table, digest
from ..settings import require

DIR = focus.DIR.parent / "voters"


def variants(q):
    s = q.kind.eq("S")
    c = q.kind.eq("C")
    r = q.kind.eq("R")
    all0 = s | c | r
    yield "全体", "全部", all0
    for name in ("S", "C", "R"):
        yield "家族剔除", name, ~q.kind.eq(name)
        yield "单一家族", name, q.kind.eq(name)
    for state in q.loc[r, "state"].unique():
        inside = q.state.eq(state)
        yield "去一个状态", state, ~inside
        yield "仅保留该状态的R", state, s | c | inside
        yield "仅该状态", state, inside
    for branch in q.loc[r, "choice"].unique():
        yield "去一种用法", branch, ~q.choice.eq(branch)
        yield "保留一种用法", branch, s | c | q.choice.eq(branch)
        yield "仅R某用法", branch, q.choice.eq(branch)
    for col in ("window", "gate"):
        for value in q.loc[r, col].unique():
            yield "仅某" + col, str(value), q[col].eq(value)
            yield "排除某" + col, str(value), ~q[col].eq(value)
    for value in (0, 0.25):
        yield "仅某延续分", str(value), s | q.margin.eq(value)
    for label, remove in (
        ("相同买点", q.gate.eq(4) & q.window.eq(480)),
        ("跟踪清单", q.plan.isin(focus.WATCH)),
        ("早晚同窗", q.window.eq(480)),
        ("接近同窗", q.window.between(360, 600)),
    ):
        yield "排除相似方法", label, ~remove
    for action, start in product(
        ("双边", "仅正侧", "仅反侧", "延迟一日", "全部"), (0, 1, 2)
    ):
        b = q.choice.eq(action) if action != "全部" else r
        ordinary = (
            q.basis.eq("等权")
            & q.threshold.eq("不限")
            & q.cycle.eq("每月")
            & q.shrink.eq(0.5)
        )
        if start == 0:
            ordinary &= q.plan.isin(["s510", "c105"])
            capital = b & q.basis.eq("均值") & q.margin.eq(0) & q.penalty.eq(20)
            active = q.window.eq(480) & q.gate.eq(4)
        elif start == 1:
            capital = b & q.basis.eq("均值") & q.margin.eq(0) & q.penalty.eq(20)
            active = q.window.eq(480) & q.gate.isin([0, 1, 4])
        else:
            capital = b & q.margin.eq(0) & q.penalty.isin([20, 60])
            active = q.window.isin([240, 480, 720]) & q.gate.isin([0, 1, 4])
        yield "缩小" + str(start), action, active & (ordinary | capital)
    # 全部三类兼顾，按参数简化，最多不超过 480 个观察账户对。
    for days, minima, bonus, gate in product([480, -1], [0, 1], [0, 1], [4, -1]):
        b = q.margin.eq(0) if bonus == 0 else q.margin.isin([0, 0.25])
        ordinary = (
            q.cycle.eq("每月")
            & q.threshold.eq("不限")
            & q.shrink.eq(0.5)
            & q.basis.isin(["等权", "最弱"][: minima + 1])
        )
        conditional = (
            r
            & q.choice.eq("双边")
            & q.penalty.eq(20)
            & q.basis.isin(["均值", "最低"][: minima + 1])
        )
        chosen = (
            (ordinary | conditional)
            & (b | q.plan.eq("c105"))
            & (q.window.eq(days) if days > 0 else q.window.isin([240, 480, 720]))
        )
        chosen &= q.gate.eq(4) if gate == 4 else q.gate.isin([0, 1, 4])
        yield "参数简化", f"{days}_{minima}_{bonus}_{gate}", chosen


def alternatives():
    from . import rank_choose as ch

    q = ch.metadata()
    with np.load(nested.read(rn.DIR, "ballots.npz")) as f:
        v = f["votes"]
        dates = f["signal"]
        require(np.array_equal(f["names"], q.plan), "观察记录与种类不符")
    samples = []
    menu = []
    sets = []
    groups = q.kind.to_numpy()
    for i, (category, name, used) in enumerate(variants(q)):
        key = used.to_numpy(bool)
        sets.append(key)
        mean = []
        sizes = {}
        for kind in "SCR":
            allowed = key & (groups == kind)
            sizes["n" + kind] = int(allowed.sum())
            tallies = v[allowed].sum(axis=0, dtype=np.float64)
            mean.append(
                tallies[:, 1:] / np.where(tallies[:, :1] > 0, tallies[:, :1], np.nan)
            )
        stack = np.stack(mean)
        n = np.isfinite(stack).sum(axis=0)
        values = np.nansum(stack, axis=0) / np.where(n > 0, n, np.nan)
        share = values[:, 0]
        samples.append(
            pd.DataFrame(
                dict(
                    signal=dates,
                    source=category,
                    setting=name,
                    scheme=i,
                    share=share,
                    first_good=values[:, 1],
                    second_good=values[:, 2],
                    positive=np.where(share > 0.5, values[:, 2], values[:, 1]),
                )
            )
        )
        menu.append(
            dict(scheme=i, source=category, setting=name, count=int(key.sum()), **sizes)
        )
    ref = proof.clock()
    require(
        np.allclose(
            ref[["share", "positive"]],
            samples[0][["share", "positive"]],
            atol=1e-12,
            rtol=1e-12,
            equal_nan=True,
        ),
        "原始观察记录不符",
    )
    table(DIR / "menu.csv", pd.DataFrame(menu))
    np.savez_compressed(
        DIR / "methods.npz",
        names=q.plan.to_numpy(str),
        membership=np.packbits(np.stack(sets), axis=1),
    )
    return pd.concat(samples, ignore_index=True)


def signals(days, decisions):
    rank = []
    quota = []
    rows = []
    for i, h in decisions.groupby("scheme", sort=True):
        x = h[h.signal.isin(days)]
        date = days.searchsorted(x.signal.to_numpy())
        times = np.diff(np.r_[date, len(days)])
        actual = np.repeat(x.share.to_numpy() > 0.5, times)
        planned = np.repeat(x.positive.to_numpy() > 0.25 + 1e-12, times)
        if i == 0:
            normal = (actual, planned)
        for j, (a, b) in enumerate(
            [(actual, planned), (actual, normal[1]), (normal[0], planned)]
        ):
            rows.append(
                dict(
                    scheme=i,
                    channel=j,
                    second_days=int(a.sum()),
                    high_days=int(b.sum()),
                )
            )
            rank.append(a)
            quota.append(b)
    return pd.DataFrame(rows), np.stack(rank), np.stack(quota)


def run(early, evidence):
    keys = focus.names(early)
    _, days, _, _, _, routes = focus.choices(early)
    offset = max(0, days.searchsorted("20180101") - 1) if early else 0
    designs, mask, high = signals(days[offset:], evidence)
    idx = designs.merge(pd.DataFrame(dict(algo=keys)), how="cross")
    years = range(2018, 2022) if early else range(2022, 2027)
    acc = []
    with pb.assets(early) as b:
        require(np.array_equal(days, b.dates), "时点错位")
        for year in years:
            first = max(0, b.stamp(str(year) + "0101") - 1)
            result = rn.paths(
                routes[:, :, offset:],
                mask,
                high,
                b.picks,
                b.sold,
                b.opening,
                b.mark,
                offset,
                first,
                len(days),
            )
            g = pd.DataFrame(result, columns=bank.DAILY)
            g[["n", "w"]] = g[["n", "w"]].astype(int)
            g["win"] = g.w / g.n.replace(0, np.nan)
            acc.append(pd.concat([idx, utility.annotate(g)], axis=1).assign(begin=year))
    return pd.concat(acc, ignore_index=True)


def main():
    init()
    observations = alternatives()
    table(DIR / "observations.csv", observations)
    combined = pd.concat(
        [run(part, observations) for part in [True, False]], ignore_index=True
    )
    actual = combined[
        (combined.scheme == 0) & (combined.begin >= 2022) & (combined.channel == 0)
    ].set_index(["algo", "begin"])
    expected = pd.read_csv(nested.read(focus.DIR, "comparison.csv")).set_index(
        ["algo", "begin"]
    )
    require(
        np.allclose(
            actual.loc[expected.index, bank.DAILY],
            expected[bank.DAILY],
            atol=1e-11,
            rtol=1e-11,
        ),
        "与目标原型不符",
    )
    table(DIR / "scores.parquet", combined)
    dump(
        DIR / "audit.json",
        dict(
            count=len(combined),
            files={
                v: digest(DIR / v)
                for v in (
                    "scores.parquet",
                    "observations.csv",
                    "methods.npz",
                    "menu.csv",
                )
            },
        ),
    )
    print(len(combined), len(expected))


if __name__ == "__main__":
    main()
