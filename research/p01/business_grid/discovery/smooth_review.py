"""用月末交易日、已成交易和独立双精度归属逐笔验证三条滚动规则。"""

import json
import numpy as np
import pandas as pd

from . import guarded, period_bank as pb, pilots, roster, roster_semantics, smooth
from .common import init, table, digest, dump
from ..settings import require

DIR = guarded.DIR / "month_review"


def normalized(history, start, stop):
    price, n, w = history
    v = price[:, start:stop]
    base = price[:, start - 1] if start else np.ones(len(v))
    trail = np.column_stack([base, v])
    dd = 1 - (trail / np.maximum.accumulate(trail, axis=1)).min(axis=1)
    num = n[:, stop - 1] - (n[:, start - 1] if start else 0)
    wins = w[:, stop - 1] - (w[:, start - 1] if start else 0)
    return np.where(
        num > 0,
        np.log(v[:, -1] / base) / np.log(2)
        + (wins - num * 0.5) / (num + 20) * 10
        - dd * 10,
        np.nan,
    )


def independent(spec, bundles, stop, width, style):
    if width == -1:
        spans = (240, 480, 720)
    else:
        spans = (width,)
    values = np.stack(
        [
            np.stack([normalized(h, stop - span, stop) for h in bundles])
            for span in spans
        ]
    ).mean(axis=0)
    a = spec[["setup", "template"]].copy()
    a["index_score"] = values.mean(axis=0) if style == "等权" else values.min(axis=0)
    a["middle"] = a.groupby("template")["index_score"].transform("median")
    a["score"] = (a.index_score + a.middle) * 0.5
    a["expert"] = a.index
    for i in range(3):
        a[f"case_{i + 1}"] = values[i]
    return (
        a.dropna()
        .sort_values(["score", "expert"], ascending=[False, True])
        .drop_duplicates("setup")
        .head(5)
    )


def gates(state, mode, offset, expert, t):
    n, w = state[1:]
    amount, threshold, delay = roster.GATES[mode]
    cut = offset + t - delay
    u = int(n[expert, cut])
    v = int(w[expert, cut])
    prior = max(0, u - amount)
    base = int(np.searchsorted(n[expert, : cut + 1], prior)) if prior else 0
    victories = v - int(w[expert, base]) if prior else v
    return dict(
        observer_sales=u,
        observer_wins=v,
        recent=min(amount, u),
        recent_wins=victories if amount else 0,
        enabled=bool(not amount or u < amount or victories >= threshold),
    )


def chronology(b, orders, enabled, options, ids):
    old = [pb.observations(True, h) for h in (1, 2, 3)]
    current = [pb.observations(False, h) for h in (1, 2, 3)]
    # 通过日收益重建拼接净值。单位净值路径只用来训练。
    bundle = []
    for a, c in zip(old, current):
        data = []
        for key in range(3):
            if key == 0:
                q = np.column_stack([np.ones(len(c[key])), c[key]])
                cumulative = a[key][:, -1:] * np.cumprod(q[:, 1:] / q[:, :-1], axis=1)
            else:
                cumulative = c[key] + a[key][:, -1:]
            data.append(np.hstack([a[key], cumulative]))
        bundle.append(data)
    with np.load(pb.ROOT / "2/series.npz") as source:
        earlier = source["dates"]
    offset = len(earlier)
    all_dates = np.r_[earlier, b.dates]
    ending = pd.Series(b.dates).groupby(pd.Series(b.dates).str[:6]).tail(1)
    # 末日未到月末，不虚构月末改选。独立核对 2022/01—2026/11 共 59 个月末。
    points = [0, *ending.index[:-1].tolist()]
    require(
        len(points) == 60
        and b.dates[points[1]] == "20220128"
        and b.dates[points[-1]] == "20261130",
        "月末换序缺失",
    )
    schedules = []
    logs = []
    for ident in ids:
        row = options.loc[ident]
        for tick, first in enumerate(points):
            stop = points[tick + 1] if tick + 1 < len(points) else len(b.dates)
            through = offset + (first + 1 if tick else 0)
            top = independent(b.book, bundle, through, row.window, row.basis)
            merged = top.expert.to_numpy(int)
            require(
                np.array_equal(
                    orders[row.group, :, first:stop],
                    np.repeat(merged[:, None], stop - first, axis=1),
                ),
                "独立评分或月末排序不一致",
            )
            schedules.append(
                top.assign(
                    id=ident,
                    signal=b.dates[first],
                    through=all_dates[through - 1],
                    rank=range(1, len(top) + 1),
                )
            )
            for t in range(first, stop):
                for side, x in enumerate(merged[:2]):
                    gate = gates(bundle[1], row.gate, offset, x, t)
                    require(enabled[row.gate, x, t] == gate["enabled"], "停用门槛异常")
                    j = int(b.picks[x, t])
                    logs.append(
                        dict(
                            id=ident,
                            signal=b.dates[t],
                            slot=side,
                            expert=int(x),
                            as_of=all_dates[offset + t - 1],
                            **gate,
                            code=b.a.p.codes[j] if j >= 0 else "",
                            j=j,
                        )
                    )
    return pd.concat(schedules, ignore_index=True), pd.DataFrame(logs)


def get(source, meta, name):
    require(digest(source / name) == meta["files"][name], "交易底稿变化 " + name)
    if name.endswith("parquet"):
        return pd.read_parquet(source / name)
    if name.endswith("csv"):
        return pd.read_csv(source / name)
    with np.load(source / name) as s:
        return dict(s)


def verify(b):
    source = smooth.directory(False)
    meta = json.loads((source / "audit.json").read_bytes())
    who = meta["primary"]
    require(len(meta["cuts"]) >= 5, "缺少截断检验")
    selection = get(source, meta, "schedule.npz")
    require(np.array_equal(selection["days"], b.dates), "日历不匹配")
    s, logs = chronology(
        b,
        selection["order"],
        selection["enabled"],
        get(source, meta, "layout.csv"),
        who,
    )
    table(DIR / "rankings.csv", s)
    table(DIR / "signals.parquet", logs)
    table(DIR / "templates.csv", pilots.attributes(b))
    frames = []
    for file in ("orders.parquet", "daily.parquet", "scores.parquet"):
        z = get(source, meta, file)
        z = z[z.id.isin(who)].copy()
        z["algo"] = "s" + z.id.astype(str)
        frames.append(z)
    tx, daily, score = frames
    actual = tx.merge(
        logs[logs.enabled],
        on=["id", "slot", "signal", "expert", "code", "j"],
        how="left",
        validate="many_to_one",
    )
    require(
        actual.enabled.notna().all() and (actual.as_of < actual.signal).all(),
        "非授权策略发出拟单",
    )
    for r in score.itertuples():
        t = actual[(actual.begin == r.begin) & (actual.id == r.id)]
        h = daily[(daily.begin == r.begin) & (daily.id == r.id)]
        require(
            len(t) == len(t.drop_duplicates(["signal", "slot"])), "同仓同日重复拟单"
        )
        done = t[t.exit.ne("")]
        require(r.n == len(done) and r.w == done.net.gt(0).sum(), "胜负口径不同")
        require(
            np.isclose(h.nav.iat[-1], r.equity)
            and np.isclose(1 - (h.nav / h.nav.cummax()).min(), r.dd),
            "逐日指标不符",
        )
    table(DIR / "orders.parquet", actual)
    table(DIR / "daily.parquet", daily)
    table(DIR / "comparison.csv", score)
    proof = pilots.check_proofs(b.a, actual, DIR)
    stats = dict(
        unique=len(proof),
        direct=int(proof.verified.sum()),
        decisions=len(actual),
        reselect=len(s),
        logs=len(logs),
        files={
            f: digest(DIR / f)
            for f in (
                "rankings.csv",
                "signals.parquet",
                "templates.csv",
                "orders.parquet",
                "daily.parquet",
                "comparison.csv",
                "proof.parquet",
                "ledger.csv",
            )
        },
    )
    dump(DIR / "audit.json", stats)
    print(stats["unique"], stats["direct"], stats["decisions"], flush=True)


def main():
    import sys
    from unittest.mock import patch

    init()
    if "review" in sys.argv:
        with patch.object(roster_semantics.roster_audit, "outpath", lambda _: DIR):
            roster_semantics.review("monthly")
        return
    with pb.assets(False) as b:
        verify(b)


if __name__ == "__main__":
    main()
