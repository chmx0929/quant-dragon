"""按买点各自已知的回撤、最近已平仓表现暂停下一次新入选，不改动持仓。"""

from itertools import product
import numpy as np
import pandas as pd
from numba import njit

from ..settings import require
from . import bank, basket, blend_grid as bg, gross, rolling, truncate
from .common import init, table, dump, digest

CYCLE = (60, 120, 240, 480, 0)
LIMIT = (10, 15, 20, 25, 30)
REST = (0, 50, 100)
SAMPLE = (4, 6, 8, 12, 16)
TEST = ("负收益", "胜率不足", "任一不佳", "两项不佳")
SCOPE = ("各自", "末位", "非首位", "整体")
JOBS = tuple(product(range(2), SCOPE)) + tuple((k, "各自") for k in (2, 3, 4))
REF = {
    "method": "回撤",
    "limit": 20,
    "span": 240,
    "reopen": 50,
    "lag": 1,
    "scope": "各自",
}


@njit(cache=True)
def brake(loss, threshold, recover):
    state = np.ones(len(loss), np.bool_)
    active = True
    for t, r in enumerate(loss):
        if active and r > threshold + 1e-12:
            active = False
        elif not active and r <= recover + 1e-12:
            active = True
        state[t] = active
    return state


def completed(b, route):
    day = []
    for seat, row in enumerate(route):
        for t in np.flatnonzero(row >= 0):
            key = int(row[t])
            j = b.picks[key, t]
            sold = b.sold[key, t]
            if 0 <= sold < len(row):
                require(sold >= t + 2 and j >= 0, "虚拟交易出现 T+1 违规")
                day.append(
                    (int(sold), seat, float(b.opening[sold, j] / b.opening[t + 1, j]))
                )
    day.sort()
    return np.asarray(day, dtype=float).reshape((-1, 3))


def switches(nav, closed):
    require(np.isfinite(nav).all() and (nav > 0).all(), "基础账户有无效净值")
    yield dict(method="无", span=0, limit=0, reopen=0), np.ones(len(nav), bool)
    for span in CYCLE:
        history = pd.Series(np.r_[1.0, nav])
        peak = (
            history.rolling(span, min_periods=1).max() if span else history.cummax()
        ).to_numpy()[1:]
        loss = 1 - nav / peak
        for limit, reopen in product(LIMIT, REST):
            yield (
                dict(method="回撤", span=span, limit=limit, reopen=reopen),
                brake(loss, limit / 100.0, limit * reopen / 10000.0),
            )
    days, _, ratio = closed.T
    require(
        (np.diff(days) >= 0).all() and (ratio > 0).all(), "已实现交易顺序或比率错误"
    )
    count = np.searchsorted(days, np.arange(len(nav)), side="right")
    equity = np.r_[1.0, np.cumprod(ratio)]
    wins = np.r_[0, (ratio > 1.0 + 1e-12).cumsum()]
    for size in SAMPLE:
        last = (count - size).clip(min=0)
        enough = count >= size
        loss = equity[count] < equity[last] * (1.0 - 1e-12)
        misses = (wins[count] - wins[last]) * 2 <= size
        for method, bad in zip(
            TEST, (loss, misses, loss | misses, loss & misses), strict=True
        ):
            yield dict(method=method, span=size, limit=0, reopen=0), ~(enough & bad)


def masks(b, design, classes):
    queue = []
    spec = []
    for k in range(5):
        v, c, w, r = basket.unit(b, design, classes, k, 0)
        closed = completed(b, r)
        days, _, ratio = closed.T
        require(
            np.array_equal(np.searchsorted(days, np.arange(len(v)), side="right"), c)
            and np.array_equal(np.r_[0, (ratio > 1 + 1e-12).cumsum()][c], w),
            "收盘虚拟胜负时间有差异",
        )
        config, active = zip(*switches(v, closed), strict=True)
        if k == 0:
            spec = list(config)
        else:
            require(spec == list(config), "开关数量变化")
        queue.append(np.stack(active))
    return np.stack(queue, axis=1), spec


def build(base, observations, spec):
    data, order, members = base
    frames = []
    seq = []
    ids = []
    for k, scope in JOBS:
        origin = order[k]
        original = data.iloc[k]
        depth = int(np.sum(members[k] >= 0))
        for lag in (1, 2):
            past = np.ones(observations.shape, dtype=bool)
            past[:, :, lag:] = observations[:, :, :-lag]
            accept = np.ones((len(spec), len(origin), origin.shape[1]), bool)
            if scope == "整体":
                accept[:] = past[:, k, :, None]
            else:
                low = {"各自": 0, "末位": depth - 1, "非首位": 1}[scope]
                for h, expert in enumerate(rolling.ANCHORS):
                    accept[:, :, low:] &= (origin[None, :, low:] != expert) | past[
                        :, 2 + h, :, None
                    ]
            enabled = np.where(accept, origin[None, :, :], -1)
            for i, rule in enumerate(spec):
                if i == 0 and (lag != 1 or scope != "各自"):
                    continue
                frames.append(
                    dict(
                        key=len(frames),
                        algo=original.algo,
                        scope=scope,
                        lag=lag,
                        seats=int(original.seats),
                        kind=int(original.kind),
                        themes=False,
                        source=k,
                        **rule,
                    )
                )
                seq.append(enabled[i])
                ids.append(members[k])
    return pd.DataFrame(frames), np.stack(seq), np.stack(ids)


def replay(early):
    stage = "past" if early else "recent"
    out = gross.DIR / "reserve"
    a = bg.sources("proxy" if early else "lagged")
    b = bank.restore("early_menu" if early else "menu", a)
    base, _ = rolling.layout(b, early)
    classes = basket.contexts(b)
    obs, spec = masks(b, base, classes)
    design = build(base, obs, spec)
    cfg, hist, labels = design
    require(
        np.array_equal(hist[:, :, :].shape, (len(cfg), len(b.dates), 3)),
        "状态维度有差异",
    )
    table(out / (stage + "_options.csv"), cfg)
    np.savez_compressed(
        out / (stage + "_rules.npz"),
        active=obs,
        prior=base[1][:5],
        dates=b.dates,
        rules=hist,
    )
    lookup = out / (stage + "_rules.npz")
    print(stage, cfg.shape, obs.shape, digest(lookup), flush=True)
    years = sorted(set(int(d[:4]) for d in b.dates))
    test = []
    cutoff = b.stamp("20250101") if not early else b.size[1]
    for begin in years:
        start = max(0, b.stamp(str(begin) + "0101") - 1)
        if early and begin == 2020:
            start += 1
        values = basket.run_all(b, design, classes, start)
        spans = {years[-1]: b.size[1]}
        if begin == years[0] and not early:
            spans[2024] = cutoff
        for through, end in spans.items():
            period = bank.summarize(values, last=end - start)
            test.append(period.assign(key=cfg.key, begin=begin, through=through))
    summary = pd.concat(test, ignore_index=True)
    table(out / (stage + "_windows.parquet"), summary)
    cuts = [34, 87, 241, 460, cutoff, 915, len(b.dates) - 38]
    checked = []
    for end in sorted(set(cuts)):
        if end == len(b.dates):
            continue
        p = truncate.truncate(b, end)
        prior = (base[0], base[1][:, :end].copy(), base[2])
        clipped, ss = masks(p, prior, classes[:, :end])
        require(
            np.array_equal(obs[:, :, :end], clipped) and spec == ss, "截断改变停用状态"
        )
        design2 = build(prior, clipped, ss)
        require(np.array_equal(design2[1], hist[:, :end]), "截断改变当晚顺序")
        if end == cutoff:
            z = summary[(summary.begin == 2022) & (summary.through == 2024)]
            check = bank.summarize(basket.run_all(p, design2, classes[:, :end]))
            require(
                np.allclose(z[bank.DAILY], check[bank.DAILY], atol=1e-11, rtol=1e-11),
                "训练段终点被未来改写",
            )
        checked.append(
            dict(
                through=b.dates[end - 1],
                inputs=int(clipped.size),
                choices=int(design2[1].size),
            )
        )
    table(out / (stage + "_prefix.csv"), pd.DataFrame(checked))
    subset = cfg.index[
        (cfg.method == "无")
        | (
            (cfg.method == "回撤")
            & (cfg.span == 240)
            & (cfg.limit == 20)
            & (cfg.reopen == 50)
        )
    ].to_numpy()
    sample = np.unique(np.r_[subset, np.arange(0, len(cfg), 37)])
    confirm = []
    for i in sample:
        first = 0 if i % 3 or early else cutoff - 1
        basket.verify(b, design, classes, int(i), first, b.size[1])
        confirm.append(dict(key=int(i), first=b.dates[first]))
    table(out / (stage + "_checks.csv"), pd.DataFrame(confirm))
    initials = pd.read_csv(
        gross.DIR / "rolling" / (stage + "_years.csv"), float_precision="round_trip"
    )
    target = initials[initials.type == "重启至末日"]
    check = (
        summary[summary.through == years[-1]]
        .merge(cfg[cfg.method == "无"], on="key")
        .merge(
            target,
            left_on=["algo", "begin"],
            right_on=["algo", "year"],
            suffixes=("", "0"),
        )
    )
    require(
        len(check) == 25
        and all(
            np.allclose(check[k], check[k + "0"], atol=1e-10, rtol=1e-10)
            for k in bank.DAILY
        ),
        "未停用时与原始回放不一致",
    )
    print(
        stage,
        "prefix",
        len(checked),
        "accounts",
        len(test),
        "spot",
        len(sample),
        flush=True,
    )
    return cfg, summary


def choices(cfg, past, recent):
    def grade(rows, begin, end):
        k = rows[(rows.begin == begin) & (rows.through == end)]
        require(np.array_equal(k.key, cfg.key), "训练列顺序有误")
        return k.combined.to_numpy()

    q = cfg.copy()
    q["early"] = grade(past, 2017, 2021)
    q["recent"] = grade(recent, 2022, 2024)
    g = q.groupby("algo")[["early", "recent"]].rank(pct=True)
    q["minimum"] = g.min(axis=1)
    pos = []
    for name, d in q.groupby("algo", sort=False):
        for how in ("无", "预先", "early", "recent", "minimum"):
            if how == "无":
                idx = int(d[d.method == "无"].key.item())
            elif how == "预先":
                idx = int(
                    d.loc[
                        np.logical_and.reduce([d[c].eq(v) for c, v in REF.items()]),
                        "key",
                    ].item()
                )
            else:
                idx = int(d[how].idxmax())
            pos.append(dict(key=idx, algo=name, selection=how))
    return pd.DataFrame(pos).merge(q, on=["key", "algo"])


def report():
    out = gross.DIR / "reserve"
    cfg = pd.read_csv(out / "recent_options.csv")
    require(cfg.equals(pd.read_csv(out / "past_options.csv")), "两套参数顺序不一致")
    past, recent = [
        pd.read_parquet(out / (stage + "_windows.parquet"))
        for stage in ("past", "recent")
    ]
    selected = choices(cfg, past, recent)
    summary = selected.merge(pd.concat([past, recent], ignore_index=True), on="key")
    table(out / "selected.csv", selected)
    table(out / "comparison.csv", summary)
    print(
        summary.loc[
            (summary.algo == rolling.GROUPS[0]) & (summary.begin == 2025),
            ["selection", "method", "span", "scope", "n", "win", "equity", "dd"],
        ].to_string(index=False),
        flush=True,
    )
    dump(
        out / "summary.json",
        dict(
            options=len(cfg),
            tests=len(past) + len(recent),
            files={
                f.name: digest(f) for f in out.iterdir() if f.name != "summary.json"
            },
        ),
    )


def main():
    init()
    for phase in ("proxy", "lagged"):
        with bg.active(phase):
            replay(phase == "proxy")
    report()


if __name__ == "__main__":
    main()
