"""每个交易日重启，先独立计算两段行情，再作逐笔复算。"""

from itertools import permutations
from unittest.mock import patch
import numpy as np
import pandas as pd
from numba import njit
from ..settings import require
from . import (
    bank,
    basket,
    blend_grid as bg,
    cascade,
    gross,
    manual,
    reference,
    vic_rank as vr,
)
from .common import init, table, dump, digest

ANCHORS = (14, 259, 567)
WIDTHS = (120, 240, 480, 0)
GROUPS = ("年度三买点", "固定双仓", "均线收复", "超跌修复", "动量加速", "均线后动量")


def control(a):
    ac = manual.Account(a)
    r = reference.set_control(ac)
    spec = pd.DataFrame(
        [
            dict(
                kind="fixed",
                mode="online",
                setup="线上",
                entry=0,
                market=0,
                cap=r.cap,
                sell=r.sell,
            )
        ]
    )
    with patch.object(bank, "load_candidates", lambda *args, **kw: (ac, ac.series)):
        return bank.create(a, spec)


def grades(z):
    """单独用中心点与各坐标的汉明距离求期望，复核逐轴扰动。"""
    grade = np.asarray(z, dtype=float)
    n = int(round(np.log(len(grade)) / np.log(3)))
    require(3**n == len(grade), "扰动档位不是完整三档")
    idx = np.arange(len(grade))
    change = np.zeros(len(grade), np.int16)
    for _ in range(n):
        change += idx % 3 != 1
        idx //= 3
    bins = np.bincount(change, weights=grade, minlength=n + 1)
    h = np.arange(n + 1)
    raw = grade[len(grade) // 2]
    vals = [
        float(np.sum(bins * (q / 3) ** h * (1 - 2 * q / 3) ** (n - h)))
        for q in (0.125, 0.5)
    ]
    return (raw + sum(vals)) / 3


def rankings(early):
    years = range(2017, 2022) if early else range(2022, 2027)
    output = []
    for k in ANCHORS:

        def field(where, name):
            z = vr.source(where, k, name).combined.to_numpy()
            return np.where(z > -1e7, z, -10.0)

        if not early:
            base = (field("past", "full") + field("past", "real2020")) * 0.5
        for year in years:
            if early:
                grade = (
                    0.0
                    if year == 2017
                    else grades(field("past", "until" + str(year - 1)))
                )
            else:
                scores = (
                    base
                    if year == 2022
                    else 0.25 * base + 0.75 * field("recent", "until" + str(year - 1))
                )
                grade = grades(scores)
            output.append(dict(year=year, expert=k, grade=grade))
    d = pd.DataFrame(output).sort_values(
        ["year", "grade", "expert"], ascending=[True, False, True]
    )
    if not early:
        z = pd.read_csv(cascade.root() / "ranking.csv")
        z = z[
            (z.window == "近期加权") & (z.method == "基准") & z.expert.isin(ANCHORS)
        ].copy()
        j = d.merge(
            z.assign(year=z.through + 1), on=["year", "expert"], validate="one_to_one"
        )
        require(
            len(j) == len(d) and np.allclose(j.grade_x, j.grade_y, rtol=0, atol=1e-8),
            "年度顺序评分复现失败",
        )
    return d


def layout(b, early, base=False):
    if base:
        f = pd.DataFrame([dict(key=0, seats=1, kind=0, themes=False, algo="online")])
        return (
            f,
            np.zeros((1, len(b.dates), 1), np.int16),
            np.array([[0]], np.int16),
        ), None
    grade = rankings(early)
    n = len(b.dates)
    priority = np.full((n, 3), -1, np.int16)
    route = np.array([int(d[:4]) for d in b.dates])
    for yr, q in grade.groupby("year"):
        pos = np.flatnonzero(route == yr)
        require(len(pos) > 0, "缺少年份")
        priority[max(0, int(pos[0]) - 1) : pos[-1] + 1] = q.expert.to_numpy()
    require(np.all(priority >= 0), "年度策略空白")
    rules = [None, (14, 567), (14,), (259,), (567,), (14, 567), *permutations(ANCHORS)]
    order = np.full((len(rules), n, 3), -1, np.int16)
    members = np.full((len(rules), 3), -1, np.int16)
    rows = []
    for i, subset in enumerate(rules):
        if subset is None:
            order[i] = priority
            members[i] = ANCHORS
        else:
            order[i, :, : len(subset)] = subset
            members[i, : len(subset)] = subset
        name = GROUPS[i] if i < len(GROUPS) else "_".join(map(str, subset))
        rows.append(
            dict(
                key=i,
                seats=2 if i == 1 else 1,
                kind=2 if i == 1 else 0,
                themes=False,
                algo=name,
            )
        )
    return (pd.DataFrame(rows), order, members), grade


@njit(cache=True)
def stats(nav, n, w, start, stop):
    base = nav[start - 1] if start > 0 else 1.0
    high = base
    dd = 0.0
    for day in range(start, stop):
        high = max(high, nav[day])
        if high > 0:
            dd = max(dd, 1 - nav[day] / high)
    times = n[stop - 1] - (n[start - 1] if start else 0)
    hits = w[stop - 1] - (w[start - 1] if start else 0)
    return times, hits, nav[stop - 1] / base if base > 0 else 0.0, dd


def metrics(x):
    x["win"] = x.w / x.n.replace(0, np.nan)
    x["combined"] = (
        np.log2(np.maximum(x.equity, 2.0**-32))
        + 10 * (x.w - 0.5 * x.n) / (x.n + 20)
        - 10 * x.dd
    )
    return x


def account(b, early=False, base=False):
    folder = gross.DIR / "rolling"
    design, grade = layout(b, early, base)
    prefix = "past" if early else ("online" if base else "recent")
    if grade is not None:
        table(folder / (prefix + "_rank.csv"), grade)
    # 原 P01 非多头路径采用行业，单仓无须同概念占用检查。
    classes = np.full_like(b.picks, -1) if base else basket.contexts(b)
    paths = []
    daily = []
    tickets = []
    scans = []
    results = []
    dates = b.dates
    n = len(dates)
    years = np.array([int(d[:4]) for d in dates])
    resets = {
        int(year): int(np.flatnonzero(years == year)[0]) for year in np.unique(years)
    }
    checks = 0
    for first in range(n):
        start = max(0, first - 1)
        # 单列真涨停记录段，要求 2020 年首个拟单在该年首日收盘产生。
        if early and first == resets[2020]:
            start = first
        validates = first in resets.values() or (first % 119 == 17 and first < n - 120)
        if early and not validates:
            continue
        nav, closed, wins = basket.run_all(b, design, classes, start)
        for i, name in enumerate(design[0].algo):
            v, c, h = nav[i], closed[i], wins[i]
            require(np.isfinite(v).all() and (v >= 0).all(), "净值错误")
            if validates:
                stop = n if first in resets.values() else min(n, first + 241)
                bets = basket.verify(b, design, classes, i, start, stop)
                checks += 1
                if first == 0 or early and first == resets[2020]:
                    if len(bets):
                        tickets.append(bets.assign(algo=name, begin=int(years[first])))
                    daily.append(
                        pd.DataFrame(
                            dict(
                                day=dates[start:],
                                nav=v,
                                n=c,
                                w=h,
                                algo=name,
                                begin=int(years[first]),
                            )
                        )
                    )
            if not early:
                for width in WIDTHS:
                    if width and first + width > n:
                        continue
                    last = first + width if width else n
                    paths.append(
                        (
                            name,
                            dates[first],
                            dates[last - 1],
                            width,
                            *stats(v, c, h, first - start, last - start),
                        )
                    )
            for year, left in resets.items():
                if first == left:
                    for label, last in [
                        ("重启至末日", n),
                        ("重启当年", resets.get(year + 1, n)),
                    ]:
                        results.append(
                            (
                                name,
                                year,
                                label,
                                dates[left],
                                dates[last - 1],
                                *stats(v, c, h, left - start, last - start),
                            )
                        )
                if first == 0:
                    last = resets.get(year + 1, n)
                    results.append(
                        (
                            name,
                            year,
                            "连续切年",
                            dates[left],
                            dates[last - 1],
                            *stats(v, c, h, left, last),
                        )
                    )
        if first in resets.values():
            scans.append(
                dict(
                    day=dates[first], rows=len(nav), length=len(v), signal=dates[start]
                )
            )
            print(prefix, scans[-1], flush=True)
    value = ["n", "w", "equity", "dd"]
    whole = metrics(
        pd.DataFrame(results, columns=["algo", "year", "type", "first", "last", *value])
    )
    if not early:
        table(
            folder / (prefix + "_starts.parquet"),
            metrics(
                pd.DataFrame(paths, columns=["algo", "first", "last", "span", *value])
            ),
        )
        if base:
            targets = [("fixed/controls.csv", "online", "online")]
        else:
            targets = [
                ("duo/comparison.csv", "双仓", "固定双仓"),
                ("focus/comparison.csv", "c447", "年度三买点"),
            ]
        for path, old, new in targets:
            x = pd.read_csv(gross.DIR / path)
            x = x[x.algo.eq(old)].sort_values("begin")
            y = whole[(whole.algo == new) & (whole.type == "重启至末日")].sort_values(
                "year"
            )
            require(
                len(x) == 5 and np.allclose(x[value], y[value], rtol=1e-10, atol=1e-10),
                "重启账户未能逐年复算 " + new,
            )
    table(folder / (prefix + "_daily.parquet"), pd.concat(daily, ignore_index=True))
    table(folder / (prefix + "_trades.parquet"), pd.concat(tickets, ignore_index=True))
    table(folder / (prefix + "_years.csv"), whole)
    print(prefix, "rechecked", checks, len(paths), flush=True)
    return checks


def summarize():
    folder = gross.DIR / "rolling"
    x = pd.read_parquet(folder / "recent_starts.parquet")
    y = pd.read_parquet(folder / "online_starts.parquet")
    z = x.merge(
        y, on=["first", "last", "span"], suffixes=("", "_p01"), validate="many_to_one"
    )
    require(
        len(z) == len(x) and not z.duplicated(["algo", "first", "span"]).any(),
        "起点配对错位",
    )
    rows = []
    for (name, span), q in z.groupby(["algo", "span"]):
        gap = q.combined - q.combined_p01
        resolved = q.n.gt(0) & q.n_p01.gt(0)
        worst = q.loc[gap.idxmin()]
        rows.append(
            dict(
                algo=name,
                span=span,
                n=len(q),
                available=int(resolved.sum()),
                ahead=float((gap > 1e-10).mean()),
                equal=float((gap.abs() <= 1e-10).mean()),
                above=float((q.equity > q.equity_p01 + 1e-10).mean()),
                safer=float((q.dd + 1e-10 < q.dd_p01).mean()),
                higher=float((q.win > q.win_p01 + 1e-10)[resolved].mean()),
                median_win=q.win.median(),
                median_dd=q.dd.median(),
                median_gain=q.equity.median() - 1,
                p01_win=q.win_p01.median(),
                p01_dd=q.dd_p01.median(),
                p01_gain=q.equity_p01.median() - 1,
                weakest=worst["first"],
                until=worst["last"],
                weak_win=worst.win,
                weak_dd=worst.dd,
                weak_gain=worst.equity - 1,
            )
        )
    table(folder / "comparison.csv", pd.DataFrame(rows))
    regimes = []
    for phase in ("past", "recent", "online"):
        q = pd.read_parquet(folder / (phase + "_trades.parquet"))
        q = q[q.entry.ne("") & q.exit.ne("")]
        market = bg.sources("proxy" if phase == "past" else "lagged").market
        tx = q.rename(columns={"bull": "recorded"}).merge(
            market[["day", "score", "bull"]],
            left_on="signal",
            right_on="day",
            validate="many_to_one",
        )
        require(len(tx) == len(q), "市场状态未配对")
        require(np.array_equal(tx.bull, tx.recorded), "交易状态与原始大盘不符")
        tx["hot"] = tx.score.ge(70)
        for keys, part in tx.groupby(["algo", "begin", "hot", "bull"]):
            regimes.append(
                dict(
                    phase=phase,
                    algo=keys[0],
                    begin=keys[1],
                    hot=keys[2],
                    bull=keys[3],
                    n=len(part),
                    w=int(part.net.gt(0).sum()),
                    win=part.net.gt(0).mean(),
                )
            )
    table(folder / "regimes.csv", pd.DataFrame(regimes))


def main():
    init()
    folder = gross.DIR / "rolling"
    checks = 0
    for early in (True, False):
        phase = "proxy" if early else "lagged"
        a = bg.sources(phase)
        with bg.active(phase):
            b = bank.restore("early_menu" if early else "menu", a)
            checks += account(b, early=early)
            del b
            if not early:
                checks += account(control(a), base=True)
        del a
    summarize()
    dump(
        folder / "status.json",
        dict(
            checks=checks,
            files={
                p.name: digest(p) for p in folder.iterdir() if p.name != "status.json"
            },
        ),
    )


if __name__ == "__main__":
    main()
