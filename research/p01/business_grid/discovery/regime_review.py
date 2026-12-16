"""用原价和复权序列单独计算状态，逐日复核两份月度名单与成交。"""

from contextlib import contextmanager
from unittest.mock import patch
import argparse
import json
import numpy as np
import pandas as pd
from . import (
    basket,
    continuity as ct,
    continuity_review as cr,
    continuity_variants as cv,
    omissions,
    period_bank as pb,
    pilots,
    regime as rg,
    roster_semantics,
    smooth,
    smooth_review as check,
)
from .common import init, table, dump, digest
from ..settings import require

DIR = rg.DIR / "review"
KEYS = (44232, 44233, 44236, 44665, 5208, 0)
NAMES = tuple("r" + str(i) for i in KEYS)


def independent_market(b):
    p = b.a.p
    # 资格及有实际收盘的股票参与市场宽度。风险否决只约束该股票的交易，不改这个指数。
    eligible = (
        p.suitable
        & np.isfinite(p.close)
        & np.isfinite(p.floor)
        & np.isfinite(p.ceiling)
    )
    eligible &= (p.floor > 0) & (p.ceiling > p.floor)
    eligible &= ~((p.floor == 0.01) & np.isin(p.ceiling, [99999.999, 999999.999]))
    priced = p.close * p.factor
    previous = np.maximum.accumulate(np.isfinite(priced), axis=0)
    eligible[0] = False
    eligible[1:] &= previous[:-1]
    require(
        np.array_equal(eligible, p.available & p.bounded & np.isfinite(p.ret)),
        "市场分母变化",
    )
    above = []
    records = []
    for day in range(b.a.begin - 1, b.a.stop):
        valid = eligible[day]
        # 与累计整数和独立。先直接乘复权因子，按百万分之一元取整后逐窗求和。
        total = np.rint(priced[day - 20 : day] * 1.0e6).sum(axis=0)
        now = np.rint(priced[day] * 1.0e6) * 20
        count = (valid & (now > total)).sum()
        near = int((valid & (now == total)).sum())
        denominator = int(valid.sum())
        above.append(count / denominator)
        if day < b.a.begin:
            continue
        m = day - b.a.begin
        rise = int((p.pct[day, valid] > 0).sum())
        market = p.index[day - 56 : day]
        possible = market[-7:].mean() > market[-28:].mean() > market.mean()
        reported = b.a.market.iloc[m]
        # 精确平价时滚动求和与直接求和的尾数可能不同，检查当日分支是否相同。
        difference = round(reported.above20 * denominator) - count
        require(
            abs(difference) <= near
            and np.isclose(rise / denominator, reported.advance)
            and bool(possible) == bool(reported.bull),
            "指数或市场广度不同",
        )
        records.append(
            dict(
                day=p.days[day],
                issues=denominator,
                rising=rise,
                count=int(count),
                equal=near,
                difference=int(difference),
                ratio=above[-1],
                previous=above[-2],
                bullish=possible,
                broad=2 * rise >= denominator,
                more=above[-1] > above[-2],
                used=reported.above20 > reported.above20_prev,
                observed=reported.above20,
                observed_prev=reported.above20_prev,
            )
        )
    frame = pd.DataFrame(records)
    for name, field in [
        ("多头", "bullish"),
        ("日内半数上涨", "broad"),
        ("宽度上升", "used"),
    ]:
        require(np.array_equal(frame[field], b.states[name]), "状态存档变化")
    exact = rg.exact_states(p, b.dates, b.states)
    require(
        np.array_equal(frame.more, exact["宽度上升"])
        and np.array_equal(2 * frame["count"] >= frame.issues, exact["半数站上20日线"]),
        "两种精确算法不符",
    )
    print(
        "breadth",
        frame.day.iat[0],
        len(frame),
        int(frame.difference.ne(0).sum()),
        int(frame.more.ne(frame.used).sum()),
        flush=True,
    )
    return frame


def params():
    folder = rg.DIR / "recent"
    header = json.loads((folder / "audit.json").read_bytes())
    for name in ("schedule.npz", "layout.csv", "scores.parquet"):
        require(digest(folder / name) == header["files"][name], "状态排名数据变动")
    layout = pd.read_csv(folder / "layout.csv")
    stats = pd.read_parquet(folder / "scores.parquet")
    with np.load(folder / "schedule.npz") as src:
        return layout, src["order"], src["enabled"], src["days"], stats


def observations(previous, current, branch):
    prior = rg.shadow(previous, branch)
    now = rg.shadow(current, branch)
    return smooth.stitching(prior, now)


def independent(bundle, stop):
    return np.stack([check.normalized(series, stop - 480, stop) for series in bundle])


def rule_scores(raw, part, begin, end, opt):
    reducer = np.min if opt.basis == "最低" else np.mean
    direct = reducer(raw, axis=0)
    if part is None:
        return direct
    scores = reducer(independent(part, end), axis=0)
    size = np.stack([q[1][:, end - 1] - q[1][:, begin - 1] for q in part]).min(axis=0)
    weight = size / np.maximum(size + opt.penalty, 1.0)
    ready = np.isfinite(scores) & np.isfinite(direct)
    result = direct.copy()
    result[ready] = (
        direct[ready] * (1.0 - weight[ready]) + weight[ready] * scores[ready]
    )
    return result


def chronology(b, layout, orders, flags, states):
    old = rg.historical(True)
    present = rg.historical(False)
    periods = pd.Series(b.dates)
    start = len(old[0])
    stamps = np.r_[old[0], b.dates]
    dates = np.r_[0, periods.groupby(periods.str[:6]).tail(1).index[:-1]]
    assert_period = dates.tolist()
    require(
        len(assert_period) == 60 and b.dates[dates[-1]] == "20261130", "月末日历不符"
    )
    full = observations(old, present, None)
    fields = {"多头": "bullish", "日内半数上涨": "broad", "宽度上升": "more"}
    cache = {}
    records = []
    proposals = []
    for key, name in zip(KEYS, NAMES, strict=True):
        row = layout.loc[key]
        ix = present[1].index(row.state)
        select = states[fields[row.state]].to_numpy(bool)
        require(np.array_equal(select, present[2][:, ix]), "历史状态与价格重算不符")
        result = np.full((2, len(b.dates)), -1, np.int16)
        for positive in (True, False):
            side = (ix, positive) if (row.choice == "双边" or not positive) else None
            if side not in cache:
                cache[side] = observations(old, present, side) if side else None
            prev = []
            for tick, t in enumerate(dates):
                end = start + (int(t) + 1 if tick else 0)
                stop = dates[tick + 1] if tick + 1 < len(dates) else len(b.dates)
                base = independent(full, end)
                grade = rule_scores(base, cache[side], end - 480, end, row)
                frame = b.book[["setup", "template"]].copy()
                frame["expert"] = frame.index
                frame["raw"] = grade
                frame["median"] = frame.groupby("template").raw.transform("median")
                frame["prior"] = frame.index.isin(prev)
                frame["score"] = (
                    frame.raw + frame["median"]
                ) * 0.5 + row.margin * frame.prior
                rank = (
                    frame.dropna()
                    .sort_values(["score", "expert"], ascending=[False, True])
                    .drop_duplicates("setup")
                    .head(5)
                )
                prev = rank.expert.head(2).tolist()
                require(len(prev) == 2, "名次未满")
                area = np.arange(t, stop)
                area = area[select[t:stop] == positive]
                result[:, area] = np.asarray(prev)[:, None]
                records.append(
                    rank.assign(
                        algo=name,
                        signal=b.dates[t],
                        start=stamps[end - 480],
                        through=stamps[end - 1],
                        rank=np.arange(1, len(rank) + 1),
                        positive=positive,
                        specialized=side is not None,
                    )
                )
        require(
            np.array_equal(orders[row.group], result), "独立重建分支名单不符 " + name
        )
        for d, experts in enumerate(result.T):
            for slot, expert in enumerate(experts):
                rec = check.gates(full[1], row.gate, start, expert, d)
                require(rec["enabled"] == flags[row.gate, expert, d], "胜率门不同")
                item = int(b.picks[expert, d])
                proposals.append(
                    dict(
                        algo=name,
                        day=b.dates[d],
                        slot=slot,
                        expert=int(expert),
                        positive=select[d],
                        as_of=stamps[start + d - 1],
                        **rec,
                        j=item,
                        code=b.a.p.codes[item] if item >= 0 else "",
                    )
                )
    return pd.concat(records, ignore_index=True), pd.DataFrame(proposals).rename(
        columns={"day": "signal"}
    )


def audit(b, states):
    layout, order, flags, days, scores = params()
    require(np.array_equal(days, b.dates), "状态日期不符")
    rankings, signals = chronology(b, layout, order, flags, states)
    histories = []
    proposals = []
    summary = []
    topics = basket.contexts(b)
    for key, label in zip(KEYS, NAMES, strict=True):
        for year in range(2022, 2027):
            start = max(0, b.stamp(str(year) + "0101") - 1)
            selected = scores[(scores.id == key) & (scores.begin == year)]
            require(len(selected) == 1, "未记录结果")
            h, o = ct.verify(
                b, order, flags, topics, selected.iloc[0], start, b.size[1]
            )
            histories.append(h.assign(algo=label, begin=year))
            proposals.append(o.assign(algo=label, begin=year))
            summary.append(selected.assign(algo=label))
    active = pd.concat(proposals, ignore_index=True).merge(
        signals[signals.enabled],
        on=["signal", "algo", "slot", "expert", "j", "code"],
        how="left",
        validate="many_to_one",
    )
    require(
        active.enabled.notna().all() and (active.as_of < active.signal).all(),
        "未授权信号",
    )
    for k, v in (
        ("comparison.csv", pd.concat(summary, ignore_index=True)),
        ("signals.parquet", signals),
        ("rankings.csv", rankings),
        ("daily.parquet", pd.concat(histories, ignore_index=True)),
        ("orders.parquet", active),
        ("templates.csv", pilots.attributes(b)),
    ):
        table(DIR / k, v)
    proof = pilots.check_proofs(b.a, active, DIR)
    names = (
        "comparison.csv",
        "signals.parquet",
        "rankings.csv",
        "daily.parquet",
        "orders.parquet",
        "templates.csv",
        "ledger.csv",
        "proof.parquet",
        "prior.csv",
        "states.csv",
    )
    dump(
        DIR / "audit.json",
        dict(
            unique=len(proof),
            direct=int(proof.verified.sum()),
            decisions=len(active),
            files={name: digest(DIR / name) for name in names},
        ),
    )
    print("orders", len(active), len(proof), int(proof.verified.sum()), flush=True)


@contextmanager
def audit_settings(layout):
    with (
        patch.object(cr, "DIR", DIR),
        patch.object(ct, "DIR", rg.DIR),
        patch.object(ct, "layout", lambda: (None, None, None, layout, None)),
        patch.object(cv, "KEYS", KEYS),
        patch.object(cv, "NAMES", NAMES),
        patch.object(omissions, "DIR", rg.DIR / "omissions"),
    ):
        yield


def main():
    init()
    p = argparse.ArgumentParser()
    p.add_argument("task", choices=["audit", "review", "windows", "omissions"])
    opts = p.parse_args()
    if opts.task == "review":
        with patch.object(roster_semantics.roster_audit, "outpath", lambda _: DIR):
            roster_semantics.review("regime")
        return
    if opts.task == "audit":
        with pb.assets(True) as b:
            past = independent_market(b)
            table(DIR / "prior.csv", past)
        with pb.assets(False) as b:
            states = independent_market(b)
            table(DIR / "states.csv", states)
            audit(b, states)
    else:
        with pb.assets(False) as b, audit_settings(params()[0]):
            if opts.task == "windows":
                cr.episodes(b)
            else:
                omissions.analyze(b, 10000)


if __name__ == "__main__":
    main()
