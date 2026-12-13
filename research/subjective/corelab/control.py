"""同一行情能否由非核心股解释？在识别当日产生替代身份，整账户重跑，严禁偷用后续走势。"""

from __future__ import annotations

from collections import defaultdict

import numpy as np
import pandas as pd
from numba import njit

from . import account
from .census import evidence
from .common import END, OUT, PERIODS, PRIMARY, period, read, save
from .grid import cache, compact, init, single_params
from .members import SOURCES


def tape(p, source, arch):
    """重建逐组成员矩阵，用于确认后资格连续性及非核心对照。仅供不重叠的行业使用。"""
    if source not in PRIMARY:
        raise ValueError("该对照只处理同日互斥的行业")
    ids = {code: k for k, (code, name) in enumerate(arch[3]["groups"])}
    member = np.full(p.valid.shape, -1, dtype=np.int16)
    for group in SOURCES[source](p, {}):
        if group.code not in ids:
            continue
        ii, jj = np.nonzero(group.mask)
        member[ii + group.start, group.cols[jj]] = ids[group.code]
    member[~p.suitable] = -1
    return member


def pools(p, source, arch, kind):
    """用另一条路径从行情区间和按日成员重建龙头。供替代实验和角色一致性核对。"""
    tape0 = tape(p, source, arch)
    _, claims, indices, _ = arch
    claims = claims[claims[:, 0] == kind]
    buckets = defaultdict(dict)
    for _, g, a, b, t, j, mask, repeat in claims:
        buckets[(int(t), int(g), int(a), int(b))][int(j)] = int(mask)
    reset = np.full_like(tape0, False, dtype=bool)
    active = tape0 >= 0
    for j in range(len(p.codes)):
        reset[1:, j] = tape0[1:, j] != tape0[:-1, j]
    # 非龙头身份会刷新最近记录。候选替代票也不能越过新的角色或分类中断。
    nonlead = claims[(claims[:, 6] & 14) > 0]
    reset[nonlead[:, 4], nonlead[:, 5]] = True
    next_stop = np.empty_like(tape0, dtype=np.int32)
    ss = np.full(len(p.codes), len(tape0), np.int32)
    for d in range(len(tape0) - 1, -1, -1):
        next_stop[d] = ss
        ss[reset[d]] = d
    events = []
    donors = []
    keep_eligible = p.available
    for (t, g, a, b), role in sorted(buckets.items()):
        lead = [j for j, mask in role.items() if mask & 1]
        if not lead:
            continue
        valid = (tape0[a : b + 1] == g).all(axis=0) & keep_eligible[a : b + 1].all(
            axis=0
        )
        jj = np.flatnonzero(valid)
        # 仅比较当时起、终点的原价与各自因子，不使用可买性或后续涨跌作为角色条件。
        gain = p.close[b, jj] * p.factor[b, jj] / (p.close[a, jj] * p.factor[a, jj]) - 1
        ordered = jj[np.argsort(-np.round(gain, 12), kind="stable")]
        if len(lead) != 1 or ordered[0] != lead[0]:
            raise AssertionError("独立重建龙头不符")
        candidates = [
            int(j) for j in ordered if j not in role and p.adj[b, j] > p.adj[a, j]
        ]
        events.append((t, g, lead[0], len(donors), len(candidates)))
        donors.extend(candidates)
    if not events or not active.any():
        raise ValueError("没有足够的事件")
    return tape0, next_stop, np.array(events, np.int32), np.array(donors, np.int32)


@njit(cache=True)
def expand(assign, events, reset, flag, usable, index, a0, a1):
    """在新角色出现或资格中断之前为每股保留最近身份，按已知低位过滤。"""
    stops = np.full(flag.shape[1], len(flag), np.int32)
    out = np.empty((len(assign) * (a1 - a0 + 1), 3), np.int32)
    size = 0
    for i in range(len(assign) - 1, -1, -1):
        j = assign[i]
        if j < 0:
            continue
        t, g = events[i, 0], events[i, 1]
        end = min(reset[t, j], stops[j], t + a1 + 1)
        stops[j] = t
        for d in range(t + a0, end):
            if flag[d, j] and usable[d, j] and np.isfinite(index[d, g]):
                out[size, 0] = d
                out[size, 1] = j
                out[size, 2] = g
                size += 1
    return out[:size].copy()


def selection_index(rec, p, rank):
    d, j = rec[:, 0], rec[:, 1]
    ii = np.lexsort((rec[:, 2], j, p.scores[rank, d, j], d))
    ptr = np.r_[0, np.cumsum(np.bincount(d, minlength=len(p.days)))].astype(np.int32)[
        None, :
    ]
    return rec[ii], ptr, np.arange(len(rec), dtype=np.int32)[None, :]


def compare(rules, p, z, source, arch, seed=170321, repeats=256):
    from .common import AGE
    from .waiting import confirmations

    base = rules["frozen"]
    for r in rules.values():
        if (
            r["role"] != 1
            or any(r[k] != base[k] for k in ("event", "entry", "age", "rank"))
            or r["entry"] != 10
        ):
            raise ValueError("本诊断只适用于本次龙头参数")
    members, reset, events, donors = pools(p, source, arch, base["event"])
    index = arch[2]
    mkt = z, account.segments(index)
    flags = confirmations(p, index)[base["event"]]
    low = (p.flags & (1 << base["entry"])) > 0
    rng = np.random.default_rng(seed)
    observed = compact(p, arch[0], index, base)[0][:, :3]
    valid = events[:, 4] > 0
    synthetic = np.full(len(events), -1, np.int32)
    balanced = 0

    def backtest(built, model, trial):
        for label, r in rules.items():
            for w in ("long", "train", "select", "review"):
                val, _, _ = account.run(
                    single_params(r),
                    p,
                    period(p.days, *PERIODS[w]),
                    mkt,
                    index,
                    built,
                    True,
                    wave=flags if label == "wave" else None,
                )
                yield dict(
                    source=source,
                    strategy=label,
                    period=w,
                    model=model,
                    trial=trial,
                    rows=len(built[0]),
                    win=val[4] * 100 / val[3] if val[3] else None,
                    **dict(zip(account.FIELDS, val, strict=True)),
                )

    out = []
    for trial in range(-2, repeats):
        if trial == -2:
            model = "original"
            assign = events[:, 2].copy()
        else:
            model = "runner" if trial == -1 else "random"
            draw = 0 if trial == -1 else rng.integers(0, events[valid, 4])
            synthetic[valid] = donors[events[valid, 3] + draw]
            assign = synthetic
        rec = expand(assign, events, reset, low, p.available, index, *AGE[base["age"]])
        built = selection_index(rec, p, base["rank"])
        if trial == -2:
            np.testing.assert_array_equal(built[0], observed)
            balanced = len(observed)
        out.extend(backtest(built, model, trial))
    # 控制组只取消角色限制，保留同一市场状态、低位、低波动和名额规则。
    d, j = np.nonzero(
        low & p.available & (members >= 0) & (p.days[:, None] >= "20220104")
    )
    g = members[d, j]
    ok = np.isfinite(index[d, g])
    rec = np.column_stack([d[ok], j[ok], g[ok]]).astype(np.int32)
    out.extend(backtest(selection_index(rec, p, base["rank"]), "market", -3))
    # 更严格的低位股票对照排除近250日内该类行情的任一在册角色。
    role_rows = arch[0]
    role_rows = role_rows[role_rows[:, 3] == base["event"]]
    noncore = np.ones_like(low)
    noncore[role_rows[:, 0], role_rows[:, 1]] = False
    non = rec[noncore[rec[:, 0], rec[:, 1]]]
    out.extend(backtest(selection_index(non, p, base["rank"]), "noncore", -4))
    info = dict(
        events=len(events),
        covered=int(valid.sum()),
        eligible_rows=balanced,
        choices=len(donors),
        seed=seed,
        iterations=repeats,
        excluded_events=int((~valid).sum()),
    )
    return out, info


def controls(threads=8):
    evidence()
    paths = read(OUT / "leaders.json")["paths"]
    rules = {k: paths[k]["rule"] for k in ("frozen", "balanced")}
    rules["wave"] = read(OUT / "wave_leader.json")["rule"]
    p, z = init(END, threads)
    stats = {}
    records = []
    for src in PRIMARY:
        out, info = compare(rules, p, z, src, cache(p, src))
        stats[src] = info
        records.extend(out)
        print(src, info, flush=True)
    df = pd.DataFrame(records)
    df.to_csv(OUT / "controls.csv", index=False, encoding="utf-8-sig")
    save(OUT / "controls.json", stats)
    rows = []
    for (src, label, w), a in df.groupby(["source", "strategy", "period"]):
        random = a[a.model == "random"]
        actual = float(a[a.model == "original"].total.iloc[0])
        rows.append(
            dict(
                source=src,
                strategy=label,
                period=w,
                actual=actual,
                runner=float(a[a.model == "runner"].total.iloc[0]),
                market=float(a[a.model == "market"].total.iloc[0]),
                noncore=float(a[a.model == "noncore"].total.iloc[0]),
                random_median=random.total.median(),
                p05=random.total.quantile(0.05),
                p95=random.total.quantile(0.95),
                pct_below=(random.total < actual - 1e-8).mean() * 100,
                random_win=random.win.median(),
                random_trades=random.closed.median(),
            )
        )
    pd.DataFrame(rows).to_csv(
        OUT / "control_summary.csv", index=False, encoding="utf-8-sig"
    )
