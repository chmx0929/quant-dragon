"""用主板可观测的交易活跃和收益分布，独立判断用第一名还是第二名。"""

import argparse
from itertools import product
from time import perf_counter

import numpy as np
import pandas as pd

from . import ballot_pool as bp, nested, relearn as rl
from .common import init, table, dump, digest
from ..settings import require

DIR = rl.DIR / "state"
PERIODS = (20, 60, 120, 180, 240, 360, 480)
SLOW = (120, 240, 480, 720)
PHASES = (1, 2, 3)
FIXED = {
    "large_up": (0.02, 0.03, 0.04, 0.05, 0.06),
    "large_down": (0.02, 0.03, 0.04, 0.05, 0.06),
    "large_spread": (-0.01, 0, 0.01, 0.02),
    "large_total": (0.04, 0.06, 0.08, 0.10),
    "limit_up": (0.005, 0.01, 0.015, 0.02, 0.025),
    "limit_down": (0.002, 0.004, 0.008, 0.01),
    "limit_spread": (0, 0.005, 0.01, 0.015),
    "advance": (0.44, 0.46, 0.48, 0.50, 0.52),
    "extreme": (0.01, 0.02, 0.03, 0.04),
    "absolute": (0.01, 0.015, 0.02, 0.025),
    "volatility": (0.015, 0.02, 0.025, 0.03),
    "amount": (1.0, 1.5, 2.0, 2.5, 3.0),
    "concentration": (0.15, 0.2, 0.25, 0.3),
    "gap_up": (0.01, 0.02, 0.03, 0.04),
    "gap_spread": (-0.01, 0, 0.01, 0.02),
    "mean": (-0.001, 0, 0.001, 0.002),
}
BASE = ("large_up", 120, "relative", 480, 1)
PROFILES = ("b_r1104", "b_r1140", "b_r8416", "b_r23400", "s510", "r23400", "c105")


def indicators(p, days):
    loc = np.array([p.pos[k] for k in days])
    require((np.diff(loc) == 1).all(), "行情日期不连续")
    sl = slice(loc[0], loc[-1] + 1)

    def price(v):
        z = np.nan_to_num(v[sl], nan=0.0) * 100
        # 除权参考价存在三位及以上小数，涨幅使用原始参考。
        return z

    valid = (p.bounded & p.available & np.isfinite(p.ret))[sl]
    close, ref, opening, cap, floor = [
        price(k) for k in (p.close, p.pre_close, p.open, p.ceiling, p.floor)
    ]
    require(
        (ref[valid] > 0).all()
        and (opening[valid] > 0).all()
        and (close[valid] > 0).all(),
        "无实际报价",
    )
    n = valid.sum(axis=1)
    require((n > 0).all(), "无行情")
    avg = np.divide(close, ref, where=valid, out=np.ones_like(close)) - 1
    delta = avg.sum(axis=1) / n
    dispersion = np.sqrt(np.maximum(0.0, (avg * avg).sum(axis=1) / n - delta**2))

    def breadth(a):
        return (a & valid).sum(axis=1) / n

    up = breadth(close >= 1.05 * ref - 1e-8)
    down = breadth(close <= 0.95 * ref + 1e-8)
    up_limit = breadth(np.rint(close) >= np.rint(cap))
    down_limit = breadth(np.rint(close) <= np.rint(floor))
    jumps = breadth(opening >= 1.02 * ref - 1e-8)
    drops = breadth(opening <= 0.98 * ref + 1e-8)
    money = np.where(valid, p.amount[sl] / 1e5, 0.0)
    require(np.isfinite(money).all() and (money.sum(axis=1) > 0).all(), "成交额缺失")
    weight = np.array(
        [
            np.partition(x, -int(k))[-int(k) :].sum() / x.sum()
            for x, k in zip(money, np.maximum(n // 100, 1), strict=True)
        ]
    )
    return pd.DataFrame(
        dict(
            day=days,
            n=n,
            large_up=up,
            large_down=down,
            large_spread=up - down,
            large_total=up + down,
            limit_up=up_limit,
            limit_down=down_limit,
            limit_spread=up_limit - down_limit,
            advance=breadth(close > ref + 1e-8),
            extreme=breadth(np.abs(avg) >= 0.08 - 1e-12),
            absolute=abs(avg).sum(axis=1) / n,
            volatility=dispersion,
            amount=money.sum(axis=1) / n,
            concentration=weight,
            gap_up=jumps,
            gap_spread=jumps - drops,
            mean=delta,
        )
    )


def market():
    from . import prior_features
    from ..peers import load_panel

    frames = []
    for early, read in ((True, prior_features.load), (False, load_panel)):
        root = rl.guarded.DIR / "switch" / ("early_menu" if early else "technical")
        base = pd.read_csv(root / "states.csv", dtype={"day": str})
        p = read()[0]
        q = indicators(p, base.day.to_numpy())
        require(
            np.array_equal(
                q.limit_up + 1e-12 >= 2 * q.limit_down, base["涨跌停比至少二"]
            ),
            "主板涨停口径不符",
        )
        frames.append(q)
        del p
    out = pd.concat(frames, ignore_index=True)
    require(
        out.day.is_monotonic_increasing
        and out.day.is_unique
        and np.isfinite(out[list(FIXED)]).all().all(),
        "市场日历错误",
    )
    return out


def signals():
    yield BASE
    for key, window in product(FIXED, PERIODS):
        tests = [("relative", s) for s in SLOW if s > window]
        tests.extend([("absolute", v) for v in FIXED[key]])
        if window in (20, 60, 120, 240):
            tests.extend([("percentile", rate) for rate in (0.25, 0.5, 0.75)])
        for (test, cut), months in product(tests, PHASES):
            t = (key, window, test, cut, months)
            if t != BASE:
                yield t


def curves(q, dates):
    idx = pd.Index(q.day).get_indexer(dates)
    require((idx >= 0).all() and (np.diff(idx) > 0).all(), "使用了不存在的观察日")
    lookup = {}
    for key, width in product(FIXED, sorted(set(PERIODS + SLOW))):
        col = q[key].rolling(width).mean()
        lookup[key, width] = col.to_numpy()[idx]
        if width in (20, 60, 120, 240):
            rolling = col.shift(1).rolling(480)
            for rate in (0.25, 0.5, 0.75):
                lookup[key, width, rate] = rolling.quantile(rate).to_numpy()[idx]
    values = []
    definitions = []
    proof = []
    for key, width, method, cut, months in signals():
        recent = lookup[key, width]
        if method == "relative":
            threshold = lookup[key, cut]
        elif method == "percentile":
            threshold = lookup[key, width, cut]
        else:
            threshold = np.full_like(recent, float(cut))
        gap = recent - threshold
        on = bp.confirm(gap, 0, 0, months)
        raw = on & np.isfinite(gap)
        valid = np.isfinite(gap)
        values.append([raw, valid])
        definitions.append(
            dict(indicator=key, window=width, method=method, cut=cut, months=months)
        )
        if len(values) == 1:
            proof.append(
                pd.DataFrame(
                    {
                        "update": dates,
                        "recent": recent,
                        "threshold": threshold,
                        "condition": raw,
                    }
                )
            )
    return pd.DataFrame(definitions), np.asarray(values), proof[0], lookup


def define(series):
    base = bp.read(rl.DIR / "control")
    dates = base.through.fillna(base["update"]).to_numpy()
    desc, values, proof, cache = curves(series, dates)
    require(
        dates[0] == "20171229" and base.through.isna().sum() == 1, "首月缺历史口径变化"
    )
    # 首月没有名次票，收盘市场状态仍可见。2022 年首日用上一交易日。
    strength = cache["large_spread", 120]
    proof["large_spread120"] = strength
    proof["update"] = base["update"]
    proof["through"] = dates
    proof["full"] = (strength > bp.EPS) & values[0, 1]
    active = values[:, 0]
    valid = values[:, 1]
    variants = {
        "spread": np.broadcast_to(strength > bp.EPS, active.shape),
        "same": active,
        "other": valid & ~active,
        "full": np.ones_like(active),
        "half": np.zeros_like(active),
        "baseline": np.broadcast_to(base.full.to_numpy(), active.shape),
        "support": np.broadcast_to(cache["limit_spread", 120] > bp.EPS, active.shape),
    }
    data = []
    masks = []
    for reverse in (False, True):
        side = (~active if reverse else active) & valid
        for style, v in variants.items():
            out = np.stack((side, v & valid), axis=1)
            data.append(desc.assign(reverse=reverse, exposure=style))
            masks.append(out)
    for side, weight, label in (
        (base.second, base.full, "control"),
        (np.zeros(len(base), bool), base.full, "first"),
        (np.ones(len(base), bool), base.full, "second"),
    ):
        data.append(
            pd.DataFrame(
                [
                    dict(
                        indicator=label,
                        window=0,
                        method=label,
                        cut=0.0,
                        months=1,
                        reverse=False,
                        exposure="baseline",
                    )
                ]
            )
        )
        masks.append(np.array([[side, weight]], bool))
    keys, index = np.unique(np.concatenate(masks, axis=0), axis=0, return_inverse=True)
    settings = pd.concat(data, ignore_index=True).assign(path=index.reshape(-1))
    settings.index.name = "id"
    settings = settings.reset_index()
    return settings, keys, proof


def audit_control(result, q, profiles):
    old = pd.read_csv(nested.read(rl.DIR / "control", "scores.csv"))
    compare = result.loc[
        result.path.eq(q.loc[q.indicator.eq("control"), "path"].iat[0])
    ]
    frame = old[old.algo.isin(profiles)].merge(
        compare, on=["begin", "algo"], validate="one_to_one"
    )
    require(
        len(frame) == len(profiles) * 9
        and all(
            np.allclose(frame[k + "_x"], frame[k + "_y"], rtol=1e-10, atol=1e-10)
            for k in rl.bank.DAILY
        ),
        "公共市场开关原始对照失配",
    )


def run(first=False):
    tic = perf_counter()
    root = DIR / ("pilot" if first else "population")
    series = market()
    q, keys, proof = define(series)
    if first:
        q = q[q.id.lt(24) | q.method.isin(("control", "first", "second"))].copy()
        used, rev = np.unique(q.path, return_inverse=True)
        keys = keys[used]
        q["path"] = rev
    table(root / "market.csv", series)
    table(root / "policies.csv", q)
    table(root / "proof.csv", proof)
    np.savez_compressed(
        root / "switches.npz", keys=keys, updates=proof["update"].to_numpy(str)
    )
    print("settings", len(q), len(keys), round(perf_counter() - tic, 2), flush=True)
    selected = [rl.PROFILES.index(a) for a in PROFILES]
    output = []
    for early in (True, False):
        src, layout = bp.prepare(early)
        for i in range(0, len(keys), 768):
            piece = bp.score(
                src, layout[:, selected], keys[i : i + 768], early, profiles=PROFILES
            )
            piece["path"] += i
            output.append(piece)
            print(early, i, len(keys), round(perf_counter() - tic, 2), flush=True)
        del src, layout
    result = pd.concat(output, ignore_index=True)
    audit_control(result, q, PROFILES)
    require(
        len(result) == len(PROFILES) * 9 * len(keys)
        and not result.duplicated(["path", "algo", "begin"]).any(),
        "开关路径错位",
    )
    table(root / "scores.parquet", result)
    primary = q[q.id.eq(0) | q.method.isin(("control", "first", "second"))].merge(
        result, on="path"
    )
    table(root / "primary.csv", primary)
    dump(
        root / "audit.json",
        dict(
            files={
                k: digest(root / k)
                for k in (
                    "market.csv",
                    "policies.csv",
                    "proof.csv",
                    "switches.npz",
                    "scores.parquet",
                    "primary.csv",
                )
            },
            switches=len(q),
            states=len(keys),
            strategies=len(PROFILES),
            runs=len(q) * len(PROFILES) * 9,
            actual=len(result),
            code=digest(__file__),
        ),
    )
    print(
        primary[primary.algo.eq("b_r1104") & primary.begin.eq(2022)][
            ["indicator", "n", "w", "equity", "dd", "combined"]
        ].to_string(index=False),
        flush=True,
    )


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--pilot", action="store_true")
    opts = cli.parse_args()
    init()
    run(opts.pilot)


if __name__ == "__main__":
    main()
