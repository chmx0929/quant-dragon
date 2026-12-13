"""固定限涨限开后，按相同标尺交叉候选、附加入场条件和退出。事后研究，见 CONDITIONAL.md。"""

from __future__ import annotations

from copy import copy
from itertools import product
from math import sqrt
from pathlib import Path

from numba import njit
import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from research.concept_roles.rotation.common import (
    COST,
    END,
    OUT,
    PERIODS,
    POOLS,
    SIDE,
    TRAIN,
    digest,
    panel,
    read,
    save,
    window,
)
from . import (
    frontier,
    group,
    integrity,
    labels,
    policy,
    portfolio,
    selection_risk as risk,
    study,
)
from .capture import DEST

FOLDER = DEST / "conditioned"
PROTOCOL = Path(__file__).with_name("CONDITIONAL.md")
GATES = (0, 1, 2, 3, 4, 5, 7, 13, *range(15, 25), *range(27, 31))
NAMES = {i: labels.BUYS[i] for i in GATES}
NAMES.update({0: "无附加要求", 13: "涨幅不超过6%时须有龙头封板或跟随强"})
BASE = (0, 0, 19)


@njit(cache=True)
def admit(k, pct, flags, risk_flag, low):
    """使用原有附加门，统一应用新的价格区间。延迟确认只在相应收盘读取。"""
    if not low < pct <= 9.5:
        return False
    if k == 13:
        return pct > 6 or bool(flags & (policy.SEAL | policy.STRONG))
    if k == 1:
        return bool(flags & policy.SEAL)
    if k == 2:
        return bool(flags & (policy.SEAL | policy.STRONG))
    if k == 3:
        return not flags & (policy.LOST | policy.FAIL)
    if k == 4:
        return not flags & policy.WEAK
    if k == 5:
        return not flags & (1 << 13)
    if k == 7:
        return not flags & policy.BREAK
    if k == 22:
        return not flags & policy.SPREAD
    if k == 23:
        return bool(flags & policy.SEAL) and not flags & policy.STRONG
    if k == 24:
        return bool(flags & (1 << 16)) and not flags & policy.WEAK
    if k == 27:
        return not flags & policy.CRASH
    if k == 28:
        return not risk_flag
    if k == 0 or k in (15, 16, 17, 18, 19, 20, 21, 29, 30):
        return True
    raise ValueError("未知的附加入场编号")


@njit(cache=True)
def ranked(keys, idx, rates, identity, flags, flow, distress, low):
    out = np.full((len(keys), len(distress)), -1, np.int32)
    for a, (pool, gate) in enumerate(keys):
        best = -1e9
        last = -1
        for i, (t, j) in enumerate(idx):
            if t != last:
                last = t
                best = -1e9
            f = flags[i, 0]
            if not admit(gate, rates[i], f, distress[t, j], low):
                continue
            score = policy.pool_key(pool, identity[i, 1], f, flow[i, 0])
            if score > best:
                best = score
                out[a, t] = i
    return out


def overlay(x, assets):
    r = copy(x)
    r.pairs = np.array(list(product(range(len(labels.POOLS)), GATES)), np.int32)
    args = (x.ids, x.pct, x.obs.rel, x.obs.flags, x.obs.flow, assets.risks)
    # 在 6% 门槛下逐日还原原始网格的买点 25，保证没有改变原同档排序。
    keys = np.array([(p, 0) for p in range(len(labels.POOLS))], np.int32)
    if not np.array_equal(ranked(keys, *args, 6.0), x.plan[x.pairs[:, 1] == 25]):
        raise ValueError("原 6% 排序未复现")
    r.plan = ranked(r.pairs, *args, 5.5)
    r.confirm = np.minimum(x.confirm, 300)
    r.items = (*x.items[:3], r.plan, r.confirm, *x.items[5:])
    original = frontier.modified(x, 5.5)
    slot = portfolio.tests_for(original, [(0, 25, 19)])[0, 0]
    if not np.array_equal(original.plan[slot], r.plan[0]) or not np.array_equal(
        original.confirm[:, 25], r.confirm[:, 0]
    ):
        raise ValueError("未还原 5.5% 方案")
    return r


def outcomes(x):
    tests = portfolio.tests_for(x)
    fields = pd.DataFrame(
        dict(pool=x.pairs[tests[:, 0], 0], gate=tests[:, 1], sell=tests[:, 2])
    )
    if len(fields) != 14784 or fields.duplicated().any():
        raise ValueError("附加交叉表坐标不完整")
    tables = [fields]
    for phase in (*PERIODS, "stress"):
        stress = phase == "stress"
        fee = COST + (0.003 if stress else 0.0)
        dates = window(x.p, *PERIODS["full" if stress else phase])
        data = portfolio.batch(x.items, tests, *dates, sqrt(1 - fee))
        frame = pd.DataFrame(data, columns=portfolio.FIELDS)
        frame["win"] = frame.wins / frame.closed.where(frame.closed > 0)
        tables.append(frame.add_prefix(phase + "_"))
    q = pd.concat(tables, axis=1)
    nav, checks = risk.returns(x.items, tests, *window(x.p), SIDE)
    error = risk.check_table(q, checks, nav)
    control = risk.references(q, ["pool", "gate"])
    names = np.array(
        [
            f"overlay-{x.source}-1-120/{a},{b},{c}"
            for a, b, c in fields.itertuples(index=False, name=None)
        ]
    )
    return q, nav, control, names, error


def compare(both):
    """两库均逐列比较，不将不同账户的较差列拼成一条虚构净值。"""
    conditions = []
    for key in POOLS:
        q = both[key].set_index(["pool", "gate", "sell"])
        base = q.loc[BASE]
        improves = (
            (q.full_total > base.full_total + 1e-9)
            & (q.full_win > base.full_win + 1e-10)
            & (q.full_dd <= base.full_dd + 1e-10)
        )
        size = q.full_closed >= base.full_closed * 0.7
        recent = (q.screen_total >= base.screen_total - 1e-9) & (
            q.review_total >= base.review_total - 1e-9
        )
        conditions.append(
            pd.DataFrame(
                {
                    "improves": improves,
                    "size": size,
                    "recent": recent,
                }
            ).add_prefix(key + "_")
        )
    result = pd.concat(conditions, axis=1)
    result["both"] = result.peer_improves & result.theme_improves
    result["also_size"] = result.both & result.peer_size & result.theme_size
    result["also_recent"] = result.also_size & result.peer_recent & result.theme_recent
    return result.reset_index()


def prior(days):
    """复用前两张表族的同批重抽结果，核对主例逐次对数差和全范围极值计数。"""
    spec = read(risk.FOLDER / "checks.json")
    if (
        spec["seed"] != risk.SEED
        or tuple(spec["lengths"]) != risk.LENGTHS
        or spec["trials"] != 5000
    ):
        raise ValueError("重抽日历设置与原试验不同")
    n = spec["trials"]
    w = np.vstack([risk.weights(len(days), length, n) for length in risk.LENGTHS])
    base = risk.series(OUT / "p01" / "standard", days)
    probe = risk.series(frontier.FOLDER / "lower-peer-550-19", days)
    buy = risk.series(frontier.FOLDER / "lower-peer-550-0", days)
    raw = pd.read_csv(risk.FOLDER / "summary.csv")
    pooled = raw[raw.family == "pooled"].copy()
    state = {}
    with np.load(risk.FOLDER / "draws.npz", allow_pickle=False) as a:
        for name, ref in [("P01", base), ("same_buy", buy)]:
            if not np.allclose(
                a["probe_" + name], w @ (probe - ref), atol=1e-9, rtol=0
            ):
                raise ValueError("日历重抽顺序错误")
            sample = pooled[pooled.base == name].iloc[0]
            state[name] = a["pooled_" + name].copy()
            state[name + "_count"] = int(sample.rows)
            state[name + "_peak"] = float(sample.peak_log)
            state[name + "_winner"] = sample.winner
    stats = risk.summarize({"pooled": state}, w, base, probe, buy, n)
    if not stats[["against_probe", "against_peak"]].equals(
        pooled[["against_probe", "against_peak"]].reset_index(drop=True)
    ):
        raise ValueError("原多次比较诊断不一致")
    return state, w, base, probe, buy, n


def main():
    study.check_lock()
    FOLDER.mkdir(exist_ok=True)
    p, cut = panel(END), panel(TRAIN)
    assets, short = portfolio.make_inputs(p, END), portfolio.make_inputs(cut, TRAIN)
    start, end = window(p)
    prior_set, w, base, probe, buy, trials = prior(p.days[start:end])
    separate = {}
    audit = {}
    both = {}
    for source in POOLS:
        x = overlay(
            portfolio.setup(p, assets, group.registry(p, source), "standard"), assets
        )
        prefix = overlay(
            portfolio.setup(cut, short, group.registry(cut, source), "standard"), short
        )
        known = integrity.truncated(prefix, x)
        q, nav, ctrl, names, error = outcomes(x)
        if source == "peer" and not np.allclose(nav[19], probe, rtol=0, atol=1e-10):
            raise ValueError("与局部主例不符")
        specs = (
            [(k, 0, 19) for k in range(len(labels.POOLS))]
            + [(0, g, 19) for g in GATES[1:]]
            + [(9, 7, 1), (2, 17, 8), (1, 24, 0), (11, 21, 45)]
        )
        tested = 0.0
        for spec in specs:
            ledger = portfolio.single(x, spec, start, end)
            err = integrity.audit_ledger(x, spec, ledger)
            tested = max(err, tested)
        print(source, "条件交叉", len(q), "账户核验", len(specs), flush=True)
        risk.accumulate([prior_set, separate], w, base, nav, ctrl, names)
        audit[source] = dict(
            n=len(q),
            truncated=known,
            ledgers=len(specs),
            max_error=error,
            ledger_error=tested,
        )
        both[source] = q
        q.to_parquet(FOLDER / (source + ".parquet"), index=False)
    result = compare(both)
    summary = risk.summarize(
        {"extension": separate, "expanded": prior_set}, w, base, probe, buy, trials
    )
    if prior_set["P01_count"] != 613872:
        raise ValueError("额外交叉表数量不符")
    result.to_csv(FOLDER / "cross.csv", index=False, encoding="utf-8-sig")
    summary.to_csv(FOLDER / "selection.csv", index=False, encoding="utf-8-sig")
    np.savez_compressed(
        FOLDER / "draws.npz",
        **{
            a + "_" + b: v[b]
            for a, v in [("extension", separate), ("expanded", prior_set)]
            for b in ("P01", "same_buy")
        },
    )
    counts = {k: int(result[k].sum()) for k in ["both", "also_size", "also_recent"]}
    save(
        FOLDER / "checks.json",
        dict(
            diagnostics_only=True, protocol=digest(PROTOCOL), cases=audit, counts=counts
        ),
    )
    print(counts, flush=True)


if __name__ == "__main__":
    with threadpool_limits(limits=8, user_api="blas"):
        main()
