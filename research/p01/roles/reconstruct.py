"""移除人工行业及概念依赖的独立底表，重建群组低点、开仓条件、排序和卖点。

一条分支保留逐日行业，只替代原观测概念。另一条从所有个股合格标的重新开始，
不要求原行业或主板等权指数的低点条件。研究程序，不改生产配置。
"""

from __future__ import annotations

from copy import copy
from itertools import product
import numpy as np
import pandas as pd

from engine.v7_index import load_sse
from research.concept_roles.rotation.common import (
    END,
    TRAIN,
    START,
    ROOT,
    POOLS,
    COST,
    PERIODS,
    panel,
    window,
    save,
    read,
)
from . import portfolio, group, stress, replace_sector as alt, study
from .capture import LENGTH

FOLDER = alt.FOLDER / "reconstructed"
TRIGGER = {
    "original": 0,
    "trail": 39,
    "weak": 19,
    "addition": 8,
    "ma": 18,
}


def market_bull(p):
    """按 P01 算上证前 7/28/56 收盘均线多头，使用原内核同一本地输入。"""
    args = read(alt.FOLDER / f"market_{p.days[-1]}.json")["args"]
    path = ROOT / args[args.index("--prehistory-dir") + 1] / "index.pkl"
    v = np.asarray(load_sse(list(p.days), allow_tushare=False, path=path)[0])
    a, b, c = [pd.Series(v).shift(1).rolling(n).mean().to_numpy() for n in (7, 28, 56)]
    if not np.isfinite(a[p.pos[START] :] + b[p.pos[START] :] + c[p.pos[START] :]).all():
        raise ValueError("上证历史区间不完整")
    return (a > b) & (b > c)


def restore(x):
    """用主板等权曲线还原另一套候选提取。核对关闭低点门的结果既未漏票也未多放行。"""
    p = x.p
    wanted = read(alt.FOLDER / f"market_{p.days[-1]}.json")["rows"]
    expected = {(s["day"], s["code"]): s for s in wanted}
    actual = set()
    errors = []
    for idx, (t, j) in enumerate(x.ids):
        day, code = p.days[t], p.codes[j]
        start = max(0, t - 250)
        lo = start + np.argmin(p.market[start : t + 1])
        change = p.adj[t, j] / p.adj[lo, j] - 1
        if not np.isfinite(change) or change < 0:
            continue
        actual.add((day, code))
        prior = expected.get((day, code))
        if prior:
            gain = p.market[t - 1] / p.market[t - 6] - 1
            if prior["pct"] != x.pct[idx] or abs(gain - prior["rank"][0]) > 1e-8:
                raise ValueError("重建涨幅或强度不符")
            errors.append(abs(change - prior["rank"][2]))
    diff = actual.symmetric_difference(expected)
    if diff or not errors or max(errors) > 1e-5:
        raise ValueError(
            f"主板低点还原不符 {len(diff)} {list(diff)[:5]} {max(errors, default=0.0)}"
        )
    return dict(
        unrestricted=len(x.ids),
        original=len(wanted),
        added=len(x.ids) - len(wanted),
        maximum=max(errors),
    )


def curve(p, r, idx, own, event):
    """建立**截至信号日才确定的**同群净值。所有回看仅供当日及以后用，绝不把成分倒填。"""
    cs = r.cols[event]
    cs = cs[(cs >= 0) & (cs != own)]
    cs = cs[(r.invalid[idx, cs] < r.times[event]) & p.available[idx, cs]]
    if len(cs) < 4:
        return None
    left = idx - 250
    if left < 0:
        raise ValueError("250 日低点预热不足")
    right = min(len(p.days), idx + LENGTH + 1)
    valid = p.available[left:right, cs] & np.isfinite(p.ret[left:right, cs])
    valid[251:] &= r.invalid[idx + 1 : right, cs] < r.times[event]
    counts = valid.sum(axis=1)
    if np.any(counts[:251] < 3):
        return None
    ret = np.where(valid, p.ret[left:right, cs], 0.0).sum(axis=1) / np.maximum(
        1, counts
    )
    value = np.cumprod(1 + ret)
    amount = np.where(valid[:251], p.amount[left : idx + 1, cs], 0.0).sum(axis=1)
    return value, counts, ret, amount


def classification(x):
    """开仓只使用 0 到 250 列。后续比较各自收盘日的卖点，只取到当时为止。"""
    p = x.p
    active = market_bull(p)
    records = []
    reversal = np.zeros((len(x.ids), LENGTH + 1), bool)
    for i, (t, j) in enumerate(x.ids):
        event, role, age = x.obs.rel[i]
        row = dict(
            day=str(p.days[t]),
            code=str(p.codes[j]),
            wave=event,
            identity=role,
            age=age,
            valid=False,
            aligned=False,
            core=role > 0,
            stock_gain=False,
            strong=False,
            full=False,
            rising=False,
            current=-1.0,
            prior=-1.0,
            gain=-9.0,
            low="",
            coverage=0,
            bull=bool(active[t]),
        )
        records.append(row)
        if event < 0:
            continue
        a = curve(p, x.reg, t, j, event)
        if a is None:
            continue
        v, n, r, amt = a
        close = v[:251]
        start = int(close.argmin())
        when = t - 250 + start
        gain = p.adj[t, j] / p.adj[when, j] - 1
        if not np.isfinite(gain):
            gain = -9.0
        ma7, ma10, ma28, ma30, ma56, ma60 = [
            close[-k - 1 : -1].mean() for k in (7, 10, 28, 30, 56, 60)
        ]
        trend = ma7 > ma28 > ma56
        full = (
            close[-1] > ma7
            and not ma10 < ma30 < ma60
            and amt[-21:-1][r[230:250] > 0].sum() >= amt[-21:-1][r[230:250] < 0].sum()
        )
        row.update(
            valid=True,
            aligned=(trend or not active[t]),
            stock_gain=gain >= 0,
            full=bool(full),
            strong=r[250] >= 0.01,
            rising=trend,
            current=r[250],
            prior=close[-2] / close[-7] - 1,
            gain=gain,
            low=str(p.days[when]),
            coverage=n[250],
        )
        for day in range(251, len(v)):
            if n[day] >= 3:
                a5, a20, a60 = [v[day - k + 1 : day + 1].mean() for k in (5, 20, 60)]
                reversal[i, day - 250] = not a5 > a20 > a60
    z = pd.DataFrame(records)
    # 只替换原行业趋势退出。保留原个股普通退出、回撤和到期以及情绪保护。
    for i, (t, j) in enumerate(x.ids):
        end = min(len(p.days), t + LENGTH + 1)
        reversal[i, 1 : end - t] &= ~x.asset.suppress[t + 1 : end, j]
    x.dates["ma"] = stress.tune_exit(x, x.asset, reversal, method=1)
    return z


def plans(x, z, free):
    if free:
        common = z.valid & z.stock_gain
        gates = {
            "unfiltered": np.ones(len(z), bool),
            "same": z.valid,
            "low": common,
            "trend": common & z.full,
            "profile": common & z.full & z.aligned,
            "profile_core": common & z.core & z.full & z.aligned,
            "profile_strong": common & z.full & z.aligned & z.strong,
            "strong_only": common & z.strong,
            "no_low": z.full & z.aligned,
        }
        sorting = {"p01": z.prior, "day": z.current, "stock": np.zeros(len(z))}
    else:
        b = market_bull(x.p)[x.ids[:, 0]]
        board = x.p.market[x.ids[:, 0]] / x.p.market[x.ids[:, 0] - 1] - 1
        gates = {
            "none": np.ones(len(z), bool),
            "same": z.valid,
            "bull_only": (~b) | (z.current >= 0.01),
            "core_strong": z.core & (z.current >= 0.01),
            "market": board >= 0.01,
            "strong": z.current >= 0.01,
        }
        gates.update(
            {
                f"bp{v}": z.current >= v / 1e4
                for v in [0, 25, 50, 75, 90, 110, 125, 150, 175, 200]
            }
        )
        sorting = {"p01": None}
    for (label, gate), (name, score), (low, high, gap) in product(
        gates.items(),
        sorting.items(),
        ((6.0, 999.0, 950), (6.0, 9.5, 300), (5.5, 9.5, 300), (5.0, 9.5, 300)),
    ):
        accept = np.asarray(gate) & (x.pct > low) & (x.pct <= high)
        if label == "unfiltered" and name != "stock":
            continue
        take = np.flatnonzero(accept)
        if free:
            # P01：优先前五日群组涨幅，再按本股票当日涨幅小者优先，再按自群组低点涨幅大者优先。
            take = take[
                np.lexsort(
                    (
                        x.ids[take, 1],
                        -z.gain.to_numpy()[take],
                        x.pct[take],
                        -np.asarray(score)[take],
                    )
                )
            ]
        t = x.ids[take, 0]
        days, idx = np.unique(t, return_index=True)
        plan = np.full(len(x.p.days), -1, np.int32)
        plan[days] = take[idx]
        yield (
            dict(
                gate=label,
                rank=name,
                low=low,
                high=high,
                gap=gap,
                signals=len(take),
                days=len(days),
            ),
            plan,
        )


def account(x, plan, sell, gap, start=START, end=END, cost=COST):
    """把逐日排序好的宽候选挂接到同一账户。每笔保留实际波段编号、边界和原价。"""
    y = copy(x)
    code = TRIGGER[sell]
    y.pairs = np.zeros((1, 2), np.int32)
    items = list(stress.account_data(x, plan, gap, x.dates[sell]))
    items[5] = np.broadcast_to(items[5], (len(x.ids), 1, code + 1))
    items[6] = np.broadcast_to(items[6], (len(x.ids), 1, code + 1))
    y.items = tuple(items)
    q = portfolio.single(y, (0, 0, code), *window(x.p, start, end), cost=cost)
    if sell == "ma":
        q.orders.loc[q.orders.action == 4, "reason"] = "同群失守均线多头"
    return q


def interested(free, params, sell):
    if params["rank"] != "p01" or params["gap"] != 300 or params["low"] == 5.0:
        return False
    if free:
        return params["gate"] in ("profile", "profile_core", "trend") and sell in (
            "original",
            "weak",
            "ma",
        )
    return params["gate"] in (
        "none",
        "same",
        "strong",
        "market",
        "bull_only",
    ) and sell in ("original", "weak", "trail", "addition")


def detail(x, params, plan, sell, label):
    out = FOLDER / label
    q = account(x, plan, sell, params["gap"])
    q.save(out)
    rows = list(q.sliced(label))
    for stage in ("review", "short"):
        y = account(x, plan, sell, params["gap"], *PERIODS[stage])
        y.save(out / stage)
        rows.append(dict(slice=f"reset-{stage}", **y.metrics(label)))
    cost = COST + 0.003
    y = account(x, plan, sell, params["gap"], cost=cost)
    rows.append(dict(slice="double", **y.metrics(label, cost=cost)))
    return rows


def inputs(p, a, reg, free):
    x = alt.inputs(p, a, reg, "market" if free else "no_concept", neutral=free)
    z = classification(x) if free else alt.state(x)
    return x, z


def verify(x, z, y, short, free):
    m = len(y.ids)
    if x.rows[:m] != y.rows:
        raise ValueError("截断股票层不同")
    pd.testing.assert_frame_equal(z.iloc[:m], short, check_exact=True)
    for k, (cue, why) in x.dates.items():
        end = len(y.p.days)
        later = np.minimum(cue[:m], end)
        if not np.array_equal(later, y.dates[k][0]) or not np.array_equal(
            np.where(later < end, why[:m], 0), y.dates[k][1]
        ):
            raise ValueError("组内卖点读取未来日期")
    trims = 0
    for (args, plan), (b, prefix) in zip(
        plans(x, z, free), plans(y, short, free), strict=True
    ):
        if args["gate"] != b["gate"] or not np.array_equal(
            plan[: len(prefix) - 1], prefix[:-1]
        ):
            raise ValueError("截断前群组排序改变")
        trims += 1
    return trims


def main():
    study.check_lock()
    FOLDER.mkdir(parents=True, exist_ok=True)
    saved = pd.read_csv(alt.FOLDER / "comparison.csv")
    proof = []
    summary = []
    accounts = []
    p, short = panel(END), panel(TRAIN)
    a, b = portfolio.make_inputs(p, END), portfolio.make_inputs(short, TRAIN)
    for src in POOLS:
        reg, rc = group.registry(p, src), group.registry(short, src)
        for free in (False, True):
            mode = "unclassified" if free else "substitute"
            x, z = inputs(p, a, reg, free)
            y, v = inputs(short, b, rc, free)
            checks = verify(x, z, y, v, free)
            cross = dict(full=restore(x), early=restore(y)) if free else {}
            if not free:
                cross["state"] = len(z)
                z.assign(
                    code=[r["code"] for r in x.rows],
                    day=[r["day"] for r in x.rows],
                    pct=x.pct,
                    wave=x.obs.rel[:, 0],
                ).to_parquet(FOLDER / f"{mode}_{src}.parquet", index=False)
            else:
                z.assign(pct=x.pct).to_parquet(
                    FOLDER / f"{mode}_{src}.parquet", index=False
                )
            proof.append(dict(mode=mode, source=src, plans=checks, **cross))
            print(proof[-1], flush=True)
            for params, plan in plans(x, z, free):
                for sell, cue in x.dates.items():
                    k = f"{mode}-{src}-{round(100 * params['low'])}-{params['gap']}-{params['gate']}-{params['rank']}-{sell}"
                    stats = stress.evaluate(x, plan, cue, params["gap"])
                    summary.append(
                        dict(
                            case=k, mode=mode, source=src, exit=sell, **params, **stats
                        )
                    )
                    if not free and params["gate"] in ("strong", "same", "none"):
                        old = saved[
                            (saved.source == src)
                            & (saved["mode"] == "no_concept")
                            & (saved["exit"] == sell)
                            & (saved.gate == params["gate"])
                            & (saved.low == params["low"])
                            & (saved.cap == params["gap"])
                            & (saved["rank"] == "baseline")
                        ].iloc[0]
                        if any(abs(old[f] - v) > 1e-8 for f, v in stats.items()):
                            raise ValueError("不能复原已有简化对照")
                    if interested(free, params, sell):
                        rows = detail(x, params, plan, sell, k)
                        for rec in rows:
                            period = {
                                "full": "full",
                                "reset-short": "short",
                                "double": "stress",
                                "reset-review": "review",
                            }.get(rec["slice"])
                            if (
                                period
                                and abs(rec["total"] * 0.01 - stats[period + "_total"])
                                > 1e-8
                            ):
                                raise ValueError("独立窗口净值和网格不符")
                        accounts.extend(rows)
            del x, y
    pd.DataFrame(summary).to_csv(FOLDER / "grid.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(accounts).to_csv(
        FOLDER / "accounts.csv", index=False, encoding="utf-8-sig"
    )
    save(FOLDER / "proof.json", proof)
    print("accounts", len(accounts), "grid", len(summary), flush=True)


if __name__ == "__main__":
    main()
