"""统计诊断。把已搜索的联动与局部网格全部纳入同步日期重抽，不调整任何交易规则。

对照固定 P01，以及逐坐标的同买点原卖点。输出的是各候选日对数收益差的和。
先按各自样本均值中心化，再在每次重抽中取整个搜索范围的最大值。
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from math import ceil
from pathlib import Path

from numba import njit, prange
import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from research.concept_roles.rotation.common import (
    END,
    OUT,
    POOLS,
    SIDE,
    digest,
    panel,
    read,
    save,
    window,
)
from . import frontier, group, portfolio, stress, study
from .capture import DEST

FOLDER = DEST / "selection_risk"
SEED = 701219
LENGTHS = (10, 20, 60)


@njit(cache=True, parallel=True)
def returns(items, tests, start, end, side):
    """在原完整时序上生成收盘盯市收益，重抽只作用于收益，不重排交易日去选股。"""
    size = end - start
    diffs = np.empty((len(tests), size), dtype=np.float64)
    checks = np.empty((len(tests), 4), np.float64)
    for i in prange(len(tests)):
        trace = np.empty((size, 10))
        tx = np.full((size, 10), -1.0)
        slot, buy, sell = tests[i]
        result = portfolio.account(
            items, slot, buy, sell, start, end, side, True, trace, tx
        )
        checks[i, :] = result[:4]
        prior = 1.0
        for t in range(size):
            diffs[i, t] = np.log(trace[t, 0] / prior)
            prior = trace[t, 0]
    return diffs, checks


def weights(n, length, count):
    """循环固定长度块。每个抽样恰好取 n 日，末段截断。去掉每个日期的一份原权重。"""
    if n < 1 or not 1 <= length <= n or count < 1:
        raise ValueError("无效的历史窗口")
    rng = np.random.default_rng(SEED + length)
    k = ceil(n / length)
    out = np.empty((count, n), dtype=np.float64)
    off = np.arange(length)
    for i in range(count):
        dates = (rng.integers(0, n, (k, 1)) + off).ravel()[:n] % n
        out[i] = np.bincount(dates, minlength=n) - 1
    return out


def series(path: Path, days):
    q = pd.read_csv(path / "nav.csv", dtype={"day": str})
    if not np.array_equal(q.day, days) or not (q.nav > 0).all():
        raise ValueError("窗口或净值异常 " + str(path))
    return np.diff(np.log(np.r_[1.0, q.nav]))


def decode_local(x):
    """把已有局部表的突破门和开盘上界转换为账户内核的索引。"""
    table = pd.read_parquet(frontier.FOLDER / "local.parquet")
    t = table[table.source == x.source].reset_index(drop=True)
    params = ["low", "high", "gap"]
    if t.duplicated(params + ["sell"]).any():
        raise ValueError("局部网格有重复坐标")
    plans = t[params[:2]].drop_duplicates().to_numpy()
    ids = {tuple(row): i for i, row in enumerate(plans)}
    ranked = np.stack([stress.first(x, *v) for v in plans])
    thresholds, ix = np.unique(t.gap.to_numpy(np.int32), return_inverse=True)
    confirm = np.tile(thresholds, (len(x.ids), 1))
    items = (
        *x.items[:3],
        ranked,
        confirm,
        x.cue,
        x.cause,
        np.zeros(len(thresholds), np.int32),
    )
    choose = [ids[tuple(r)] for r in t[params[:2]].to_numpy()]
    tests = np.column_stack([choose, ix, t.sell]).astype(np.int32)
    return items, tests, t, params


def references(t, params):
    """每一行的同池同买点、只把卖点还原为 0 的行号。"""
    idx = t[t.sell == 0].reset_index(names="row").set_index(params).row
    controls = idx.reindex(pd.MultiIndex.from_frame(t[params]))
    if not controls.notna().all():
        raise ValueError("缺少原卖点对照")
    return controls.to_numpy(int)


def check_table(t, check, logs):
    target = t[["full_total", "full_dd", "full_closed", "full_wins"]].to_numpy()
    if not np.isfinite(logs).all() or not np.allclose(check, target, rtol=0, atol=1e-9):
        raise ValueError("逐日复核未还原网格统计")
    err = np.abs(np.expm1(logs.sum(axis=1)) - target[:, 0])
    if np.max(err) > 1e-8:
        raise ValueError("收益乘积不符")
    return float(err.max())


def expand(x, local, source, mode, lag, age):
    if local:
        items, tests, tab, params = decode_local(x)
    else:
        items = x.items
        tests, index = study.keys(x)
        tab = study.grid(mode, source, lag, age)
        params = ["pool", "buy"]
        if not index.equals(tab[list(index.columns)]):
            raise ValueError("网格顺序不一致")
    returns_, stats = returns(items, tests, *window(x.p), SIDE)
    err = check_table(tab, stats, returns_)
    st = "local" if local else mode
    label = f"{st}-{source}-{lag}-{age}"
    meta = [
        label + "/" + ",".join(str(n) for n in v)
        for v in tab[[*params, "sell"]].itertuples(index=False, name=None)
    ]
    ctrl = references(tab, params)
    return returns_, ctrl, np.array(meta), err


def accumulate(sets, w, base, raw, ctrl, labels, bins=256):
    """所有账户共享一套日期索引。原卖点的净值也随各自持仓独立演进。"""
    scores = raw.sum(axis=1)
    for name, observed in (
        ("P01", scores - base.sum()),
        ("same_buy", scores - scores[ctrl]),
    ):
        for state in sets:
            state[name + "_count"] = state.get(name + "_count", 0) + len(raw)
            k = int(np.argmax(observed))
            if observed[k] > state.get(name + "_peak", -np.inf):
                state[name + "_peak"] = float(observed[k])
                state[name + "_winner"] = labels[k]
            if name not in state:
                state[name] = np.full(len(w), -np.inf)
    b = w @ base
    for left in range(0, len(w), bins):
        end = min(left + bins, len(w))
        part = w[left:end] @ raw.T
        against = part.max(axis=1) - b[left:end]
        same = (part - part[:, ctrl]).max(axis=1)
        for state in sets:
            for key, high in (("P01", against), ("same_buy", same)):
                np.maximum(state[key][left:end], high, out=state[key][left:end])


def summarize(sets, w, base, probe, buy, trials):
    rows = []
    for family, state in sets.items():
        for key, series_ in (("P01", probe - base), ("same_buy", probe - buy)):
            for j, length in enumerate(LENGTHS):
                draw = slice(trials * j, trials * (j + 1))
                mx = state[key][draw]
                raw = w[draw] @ series_
                observed = series_.sum()
                # 5.5% 的候选只包含在价格局部表、两库局部表和总表。
                if family in ("pooled", "local", "local-peer") and np.any(
                    mx < raw - 1e-8
                ):
                    raise ValueError("候选未包含在搜索分布中")
                peak = state[key + "_peak"]
                rows.append(
                    dict(
                        family=family,
                        base=key,
                        block=length,
                        trials=trials,
                        rows=state[key + "_count"],
                        observed_log=observed,
                        peak_log=peak,
                        winner=state[key + "_winner"],
                        median=float(np.median(mx)),
                        q95=float(np.quantile(mx, 0.95)),
                        candidate_hits=int(np.sum(raw >= observed - 1e-10)),
                        against_probe=int(np.sum(mx >= observed - 1e-10)),
                        against_peak=int(np.sum(mx >= peak - 1e-10)),
                    )
                )
    return pd.DataFrame(rows)


def main(trials):
    study.check_lock()
    FOLDER.mkdir(exist_ok=True)
    p = panel(END)
    a = portfolio.make_inputs(p, END)
    manifest = read(DEST / "grid.json")
    start, end = window(p)
    days = p.days[start:end]
    base = series(OUT / "p01" / "standard", days)
    probe = series(frontier.FOLDER / "lower-peer-550-19", days)
    buy = series(frontier.FOLDER / "lower-peer-550-0", days)
    w = np.vstack([weights(len(days), length, trials) for length in LENGTHS])
    checks = []
    buckets = defaultdict(dict)
    for source in POOLS:
        reg = group.registry(p, source)
        for t in manifest["files"]:
            if t["source"] != source:
                continue
            mode, lag, age = t["mode"], t["lag"], t["age"]
            if digest(DEST / t["file"]) != t["sha256"]:
                raise ValueError("网格指纹不同")
            x = portfolio.setup(p, a, reg, mode, lag, age)
            standard = mode == "standard" and (lag, age) == (1, 120)
            for local in [True, False] if standard else [False]:
                nav, ctrl, labels, err = expand(x, local, source, mode, lag, age)
                if not local and len(nav) != t["n"]:
                    raise ValueError("行数不符")
                scopes = ["pooled"]
                if local:
                    scopes.extend(["local", "local-" + source])
                    if source == "peer":
                        ix = np.flatnonzero(labels == "local-peer-1-120/5.5,9.5,300,19")
                        if len(ix) != 1 or not (
                            np.allclose(nav[ix[0]], probe, rtol=0, atol=1e-10)
                            and np.allclose(nav[ctrl[ix[0]]], buy, rtol=0, atol=1e-10)
                        ):
                            raise ValueError("局部候选核对失败")
                else:
                    scopes.extend(["grid", mode])
                    if mode == "standard" and not np.allclose(
                        nav[0], base, rtol=0, atol=1e-10
                    ):
                        raise ValueError("P01 复现失败")
                accumulate([buckets[k] for k in scopes], w, base, nav, ctrl, labels)
                checks.append(
                    dict(first=labels[0], last=labels[-1], n=len(nav), max_error=err)
                )
                print(checks[-1], flush=True)
                del nav
    result = summarize(buckets, w, base, probe, buy, trials)
    if (
        buckets["pooled"]["P01_count"] != 584304
        or buckets["grid"]["P01_count"] != 571200
    ):
        raise ValueError("搜索范围不全")
    result.to_csv(FOLDER / "summary.csv", encoding="utf-8-sig", index=False)
    np.savez_compressed(
        FOLDER / "draws.npz",
        **{
            f"{k}_{key}": d[key]
            for k, d in buckets.items()
            for key in ("P01", "same_buy")
        },
        probe_P01=w @ (probe - base),
        probe_same_buy=w @ (probe - buy),
    )
    save(
        FOLDER / "checks.json",
        dict(seed=SEED, trials=trials, lengths=LENGTHS, groups=checks),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trials", type=int, default=5000)
    args = parser.parse_args()
    with threadpool_limits(limits=8, user_api="blas"):
        main(args.trials)
