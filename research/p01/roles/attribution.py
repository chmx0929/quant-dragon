"""固定 188 个信号日和全部可成交机会，分离买入、卖出和后续空仓路径的贡献。

仅是条件对照，不扩充入选参数。置换时保留真实卖点，故不等于打乱建库角色。
"""

from __future__ import annotations


import numpy as np
import pandas as pd
from numba import njit

from research.concept_roles.rotation.common import END, POOLS, panel, window
from . import (
    condition_report as extra,
    group,
    opportunity,
    policy,
    portfolio,
    resilience,
    selection_risk,
    study,
)


HERE = extra.HERE
TRIALS = 10_000
SEED = 270413
SPECS = ((0, 0), *extra.SUBJECTS)
PAIRS = (
    ((0, 4), (0, 0)),
    ((12, 0), (0, 0)),
    ((12, 4), (0, 0)),
    ((12, 4), (0, 4)),
    ((12, 4), (12, 0)),
)


def arrange(calls, pool, gate):
    """只对完整的收盘候选排序。不使用次日是否可买。"""
    q = calls[~calls.weak] if gate else calls
    by, up = ["t"], [True]
    if pool:
        by.append("strong")
        up.append(False)
    ranked = q.sort_values([*by, "rank"], ascending=[*up, True])
    return ranked.drop_duplicates("t").set_index("t")


def signal_effect(x, scope, w):
    calls = opportunity.candidates(x, "limit")
    calls["strong"] = (x.obs.flags[calls.idx, 0] & policy.CONFIRMED) != 0
    events = pd.read_parquet(opportunity.OUT / "events.parquet")
    events = events[(events.source == x.source) & (events.rule == "limit")]
    calls = calls.merge(
        events[["idx", "code", "signal", "weak", "r0", "r19", "r39"]],
        on=["idx", "code", "signal", "weak"],
        how="left",
        validate="one_to_one",
        sort=False,
    )
    if not np.array_equal(
        calls.bought, calls[["r0", "r19", "r39"]].notna().all(axis=1)
    ):
        raise ValueError("无法按收盘候选还原全部交易机会")
    first = {spec: arrange(calls, *spec) for spec in SPECS}
    ix = first[0, 0].index
    paired, held, outcomes = [], [], []
    for a, b in PAIRS:
        this, old = first[a].reindex(ix), first[b].reindex(ix)
        different = this.idx.fillna(-1) != old.idx.fillna(-1)
        for t in ix[different]:
            row = dict(
                source=x.source,
                pool=a[0],
                gate=a[1],
                ref_pool=b[0],
                ref_gate=b[1],
                day=first[0, 0].loc[t, "signal"],
            )
            for title, frame in [("new", this), ("old", old)]:
                for field in (
                    "code",
                    "rank",
                    "weak",
                    "strong",
                    "bought",
                    "r0",
                    "r19",
                    "r39",
                ):
                    row[title + "_" + field] = frame.loc[t, field]
            outcomes.append(row)
        for sell in (0, 19, 39):
            new_ret, old_ret = (q["r" + str(sell)] for q in (this, old))
            delta = new_ret.fillna(0) - old_ret.fillna(0)
            mask = different & new_ret.notna() & old_ret.notna()
            for name, d in [
                ("all", delta),
                ("changed", delta[different]),
                ("both", delta[mask]),
            ]:
                paired.append(
                    dict(
                        source=x.source,
                        pool=a[0],
                        gate=a[1],
                        ref_pool=b[0],
                        ref_gate=b[1],
                        sell=sell,
                        scope=name,
                        higher=int((d > 1e-9).sum()),
                        lower=int((d < -1e-9).sum()),
                        **opportunity.day_stats(d, scope[0], w),
                    )
                )
    for pool, gate in extra.SUBJECTS:
        for sell in [0, 19]:
            ref = extra.tag(x.source, pool, gate, sell, 1)
            ledger = pd.read_csv(HERE / ref / "orders.csv", dtype={"signal": str})
            slots = first[pool, gate].set_index("idx")
            chosen = slots.loc[ledger.candidate]
            if not (
                np.array_equal(chosen.signal, ledger.signal)
                and np.array_equal(chosen.bought, ledger.entry.notna())
                and np.allclose(
                    chosen["r" + str(sell)],
                    100 * ledger.net,
                    atol=1e-8,
                    rtol=0,
                    equal_nan=True,
                )
            ):
                raise ValueError("独立排序无法还原实际交易 " + ref)
            actual = chosen[chosen.bought]
            for base in [0, 1, 6, 7, 8, 39]:
                detail = events.set_index("idx").loc[actual.index]
                diff = detail.r19 - detail["r" + str(base)]
                diff.index = detail.t
                held.append(
                    dict(
                        case=ref,
                        source=x.source,
                        pool=pool,
                        gate=gate,
                        held_by=sell,
                        against=base,
                        win19=100 * (detail.r19 > 1e-9).mean(),
                        win_ref=100 * (detail["r" + str(base)] > 1e-9).mean(),
                        higher=int((diff > 1e-9).sum()),
                        lower=int((diff < -1e-9).sum()),
                        **opportunity.day_stats(diff, scope[0], w),
                    )
                )
    return calls, paired, held, outcomes


def permutations(calls, key, n, rng):
    """分层内置换布尔标记。首行固定为真实标记。每行保留各层数量。"""
    if key == "weak":
        parts = (
            calls[calls.seen]
            .assign(year=calls.signal.str[:4], band=calls["rank"].clip(upper=3))
            .groupby(["year", "band"])
        )
    elif key == "strong":
        parts = calls[~calls.weak & (calls.group_n >= 4)].groupby("t")
    else:
        raise ValueError(key)
    value = calls[key].to_numpy(bool)
    tests = np.tile(value, (n + 1, 1))
    for pos in parts.groups.values():
        target = np.asarray(pos, int)
        if value[target].all() or not value[target].any():
            continue
        tests[1:, target] = rng.permuted(tests[1:, target], axis=1)
        if not (tests[:, target].sum(axis=1) == value[target].sum()).all():
            raise ValueError("层内数量不守恒")
    return tests


@njit(cache=True)
def run_many(ix, t, slots, weak, strong, ids, bars, cue, start, stop, width):
    """行 0 原样，随后只变过滤或排序。每天先放强组，再按原序放其余符合者。"""
    r = np.empty((len(weak), 7))
    b = np.full((len(bars), width), -1, np.int32)
    blank = np.zeros(len(bars), np.bool_)
    for k in range(len(weak)):
        last = -1
        offset = 0
        for z in range(len(t)):
            day = t[z]
            if day != last:
                offset = 0
                last = day
                b[day].fill(-1)
            if not weak[k, z]:
                pos = offset
                if strong[k, z]:
                    while pos > 0 and not strong[k, b[day, pos - 1]]:
                        b[day, pos] = b[day, pos - 1]
                        pos -= 1
                b[day, pos] = z
                offset += 1
        # 先用候选表内的位置完成稳定排序，再转成完整底表上的原始候选编号。
        last = -1
        for day in t:
            if day == last:
                continue
            last = day
            for j in range(width):
                if b[day, j] < 0:
                    break
                b[day, j] = ix[b[day, j]]
        values = resilience.simulate(
            b, ids, bars, cue, slots, 300, start, stop, blank, blank
        )
        r[k, 0], r[k, 1], r[k, 2], r[k, 3], r[k, 4], r[k, 5], r[k, 6] = values
    return r


def rejection(x, q, dates, rng):
    rows = []
    expected = (
        pd.read_csv(HERE / "accounts.csv").query('slice=="full"').set_index("case")
    )
    for key in ["weak", "strong"]:
        tests = permutations(q, key, TRIALS, rng)
        if key == "weak":
            pool = 0
            weak, strong = tests, np.zeros_like(tests)
        else:
            pool = 12
            weak, strong = np.tile(q.weak.to_numpy(), (len(tests), 1)), tests
        for slots in (1, 3):
            name = extra.tag(x.source, pool, 4, 19, slots)
            values = run_many(
                q.idx.to_numpy(),
                q.t.to_numpy(),
                slots,
                weak,
                strong,
                x.ids,
                x.items[0],
                x.cue[:, 0, 19],
                *dates,
                int(q["rank"].max()),
            )
            result = pd.DataFrame(
                values,
                columns=["total", "dd", "closed", "wins", "win", "missed", "delayed"],
            )
            result[["total", "dd", "win"]] *= 100
            if not np.allclose(
                result.iloc[0],
                expected.loc[name, result.columns].astype(float),
                atol=1e-7,
                rtol=0,
            ):
                raise ValueError("原样重放不一致 " + name)
            rows.append(
                result.assign(
                    case=name,
                    source=x.source,
                    slots=slots,
                    key=key,
                    draw=np.arange(len(result)),
                )
            )
    return pd.concat(rows, ignore_index=True)


def main():
    study.check_lock()
    p = panel(END)
    dates = window(p)
    w = selection_risk.weights(dates[1] - dates[0], 20, opportunity.DRAWS)
    assets = portfolio.make_inputs(p, END)
    rng = np.random.default_rng(SEED)
    combined = {"decision": [], "fixed": [], "switched": [], "gate_placebo": []}
    for source in POOLS:
        x = portfolio.setup(p, assets, group.registry(p, source), "standard")
        q, paired, held, moved = signal_effect(x, dates, w)
        for key, rows in zip(
            ("decision", "fixed", "switched"), (paired, held, moved), strict=True
        ):
            combined[key].append(pd.DataFrame(rows))
        combined["gate_placebo"].append(rejection(x, q, dates, rng))
    for key, frames in combined.items():
        df = pd.concat(frames, ignore_index=True)
        print(key, len(df))
        if key == "gate_placebo":
            df.to_parquet(HERE / (key + ".parquet"), index=False)
            display = []
            for name, z in df.groupby("case"):
                actual = z[z.draw == 0].iloc[0]
                r = z[z.draw > 0]
                wins = r.total >= actual.total - 1e-9
                not_worse = (
                    wins & (r.win >= actual.win - 1e-9) & (r.dd <= actual.dd + 1e-9)
                )
                display.append(
                    dict(
                        case=name,
                        key=actual.key,
                        trials=len(r),
                        total=actual.total,
                        median=r.total.median(),
                        q025=r.total.quantile(0.025),
                        q975=r.total.quantile(0.975),
                        at_least=int(wins.sum()),
                        all_three=int(not_worse.sum()),
                    )
                )
            df = pd.DataFrame(display)
        df.to_csv(HERE / (key + ".csv"), index=False, encoding="utf-8-sig")


if __name__ == "__main__":
    main()
