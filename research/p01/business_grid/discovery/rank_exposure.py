"""名次切换后的现金保留。用当晚已知比例建立新仓，旧仓不调仓。"""

from itertools import product
from time import perf_counter
import numpy as np
import pandas as pd
from numba import njit, prange
from . import nested, rank_records as rec, rank_switch as rs, utility
from .common import init, table, dump, digest
from ..settings import require

DIR = rs.DIR.parent / "exposure"
WINDOWS = (480, 240, 960, 0, -1)
RATIOS = (0.5, 0.25, 0.35, 0.40, 0.45, 0.55, 0.60, 0.65, 0.70, 0.75, 0.8, 0.9)
LEVELS = (0.5, 0.25, 0.30, 0.35, 0.4, 0.45, 0.55, 0.6, 0.65, 0.7, 0.75)
STYLES = (
    "当选名次",
    "两名平均",
    "两名都强",
    "较强一名",
    "相对胜出",
    "当选胜率",
    "当选上涨",
)


def average(values, accepted, groups):
    scores = []
    for group in groups:
        valid = accepted[group]
        use = np.sum(valid, axis=0)
        x = np.where(valid, values[group], 0).sum(axis=0)
        scores.append(np.divide(x, use, out=np.full(len(use), np.nan), where=use > 0))
    resolved = np.asarray(scores)
    coverage = np.sum(np.isfinite(resolved), axis=0)
    return np.divide(
        np.nansum(resolved, axis=0),
        coverage,
        out=np.full(len(coverage), np.nan),
        where=coverage > 0,
    )


def evidence():
    q = pd.read_csv(nested.read(rec.DIR, "methods.csv"))
    groups = [q.kind.to_numpy() == s for s in "SCR"]
    with np.load(nested.read(rec.DIR, "marks.npz")) as z:
        raw = z["values"]
        days = z["signal"]
        observed = z["observed"]
    require(len(q) == raw.shape[1] and np.all(observed <= days), "名次历史前视")
    worth = rec.scores(raw)
    lookup = []
    windows = []
    ratios = []
    for k, w in enumerate(WINDOWS):
        groups0 = [k] if w >= 0 else [0, 1, 2]
        valid = (raw[:, :, :, groups0, 0] >= 4).all(axis=-1).all(axis=0)
        score = worth[:, :, :, groups0].mean(axis=-1)
        series = raw[:, :, :, groups0, :]
        grade = score[1] - score[0]
        ratio = average(
            np.where(grade > 1.0e-10, 1.0, np.where(grade < -1e-10, 0.0, 0.5)),
            valid,
            groups,
        )
        ratios.append(ratio)
        for i in range(2):
            x = series[i]
            majority = (x[:, :, :, 1] / np.maximum(x[:, :, :, 0], 1.0)).mean(
                axis=2
            ) > 0.5
            earn = x[:, :, :, 2].mean(axis=2) > 1.0
            lookup.append(average(score[i] > 0, valid, groups))
            windows.append(
                (average(majority, valid, groups), average(earn, valid, groups))
            )
    main = ratios[0] > 0.5
    flipped = np.asarray(main, int)
    index = np.arange(len(days))
    pieces = []
    for j, w in enumerate(WINDOWS):
        a = np.asarray(lookup[2 * j : 2 * j + 2])
        extra = np.stack(windows[2 * j : 2 * j + 2])
        records = dict(
            zip(
                STYLES,
                [
                    a[flipped, index],
                    a.mean(axis=0),
                    a.min(axis=0),
                    a.max(axis=0),
                    np.where(main, ratios[j], 1 - ratios[j]),
                    extra[flipped, 0, index],
                    extra[flipped, 1, index],
                ],
                strict=True,
            )
        )
        pieces.append(
            pd.DataFrame(
                dict(
                    signal=days,
                    cutoff=observed,
                    width=w,
                    share=ratios[j],
                    second=main,
                    **records,
                )
            )
        )
    return pd.concat(pieces, ignore_index=True)


def plans(monthly, daily):
    designs = []
    ratios = []
    for window in WINDOWS:
        f = monthly[(monthly.width == window) & monthly.signal.isin(daily.day)].copy()
        t = daily.day.to_numpy().searchsorted(f.signal.to_numpy())
        require(
            t[0] == 0
            and np.array_equal(
                daily.second,
                np.repeat(f.second.to_numpy(), np.diff(np.r_[t, len(daily)])),
            ),
            "与切换日期不符",
        )
        for style, cut, delay in product(STYLES, LEVELS, [0, 1]):
            use = f[style].to_numpy() > cut + 1.0e-12
            shift = t.copy()
            shift[1:] += delay
            open_day = np.repeat(use, np.diff(np.r_[shift, len(daily)]))
            for quota in RATIOS:
                designs.append(
                    dict(
                        signal=style,
                        width=window,
                        threshold=cut,
                        delay=delay,
                        reserve=quota,
                    )
                )
                ratios.append(np.where(open_day, 1.0, quota))
    for value in (*RATIOS, 1.0):
        designs.append(
            dict(signal="常量", width=0, threshold=0, delay=0, reserve=value)
        )
        ratios.append(np.full(len(daily), value))
    return pd.DataFrame(designs).rename_axis("scheme").reset_index(), np.stack(ratios)


def schedule(h, orders):
    dates = h.day.to_numpy()
    anchor = np.full(len(dates), -1, np.int32)
    for row in orders[orders.entry.ne("")].sort_values("signal").itertuples():
        first = dates.searchsorted(row.signal)
        stop = dates.searchsorted(row.exit) if row.exit else len(dates) - 1
        require(
            dates[first] == row.signal
            and dates[first + 1] == row.entry
            and not (anchor[first + 1 : stop + 1] >= 0).any(),
            "同日交易冲突",
        )
        anchor[first + 1 : stop + 1] = first
        if row.exit:
            require(
                np.isclose(
                    h.nav.iat[stop] / h.nav.iat[first] - 1,
                    row.net,
                    rtol=1e-10,
                    atol=1e-10,
                ),
                "持仓区间收益不符",
            )
    return anchor


@njit(cache=True, parallel=True)
def forward(ratios, owner, nav):
    results = np.empty((len(ratios), 2))
    for i in prange(len(ratios)):
        peak = initial = value = 1.0
        draw = 0.0
        for t in range(len(nav)):
            signal = owner[t]
            if signal >= 0:
                if signal == t - 1:
                    initial = value
                value = initial * (1 + ratios[i, signal] * (nav[t] / nav[signal] - 1))
            peak = max(peak, value)
            draw = max(draw, 1.0 - value / peak)
        results[i, 0] = value
        results[i, 1] = draw
    return results


def independent(h, orders, quota):
    dates = h.day.to_numpy()
    money = 1.0
    amount = 0.0
    owner = -1
    filled = {row.entry for row in orders.itertuples() if row.entry}
    exits = {row.exit for row in orders.itertuples() if row.exit}
    pending = {row.signal for row in orders.itertuples()}
    history = []
    allocated = 0.0
    for t, day in enumerate(dates):
        if day in filled:
            require(
                owner < 0 and allocated > 0.0 and money >= allocated - 1.0e-10,
                "提前交易或没有下单比例",
            )
            money -= allocated
            amount = allocated
            owner = t - 1
        if owner >= 0:
            amount *= h.nav.iat[t] / h.nav.iat[t - 1]
        if day in exits:
            money += amount
            amount = 0.0
            owner = -1
        allocated = 0.0
        if day in pending:
            require(owner < 0, "持仓中委托")
            allocated = money * quota[t]
        history.append((money + amount, money, amount, allocated))
    return pd.DataFrame(history, columns=["nav", "cash", "market", "proposed"])


def run(name, observations):
    timer = perf_counter()
    base = rs.DIR / name
    dest = DIR / name
    daily = pd.read_csv(nested.read(base, "signal.csv"), dtype={"day": str})
    detail = pd.read_parquet(nested.read(base, "daily.parquet"))
    tickets = pd.read_parquet(nested.read(base, "orders.parquet"))
    design, quotas = plans(observations, daily)
    table(dest / "designs.csv", design)
    np.savez_compressed(
        dest / "quotas.npz", day=daily.day.to_numpy(dtype=str), values=quotas
    )
    acc = []
    proof = []
    for (method, year), h in detail[detail.id.lt(len(rs.BASE))].groupby(
        ["id", "begin"]
    ):
        q = tickets[tickets.id.eq(method) & tickets.begin.eq(year)]
        start = daily.day.to_numpy().searchsorted(h.day.iat[0])
        require(np.array_equal(daily.day.to_numpy()[start:], h.day), "日历对齐错误")
        weights = quotas[:, start:]
        anchor = schedule(h, q)
        raw = forward(weights, anchor, h.nav.to_numpy())
        v = pd.DataFrame(raw, columns=["equity", "dd"])
        v["n"] = int(h.n.iat[-1])
        v["w"] = int(h.w.iat[-1])
        v["win"] = v.w / v.n.replace(0, np.nan)
        results = utility.annotate(v).assign(
            scheme=design.scheme, id=method, begin=year, plan=rs.BASE[method]
        )
        require(
            np.isclose(v.equity.iat[-1], h.nav.iat[-1], rtol=1e-10, atol=1e-10),
            "满仓未复现",
        )
        acc.append(results)
        for ix in np.unique(
            [
                0,
                len(design) - 1,
                results.combined.idxmax(),
                (year + method * 57) % len(design),
            ]
        ):
            ledger = independent(h, q, weights[ix])
            observed = np.array(
                [ledger.nav.iat[-1], 1 - (ledger.nav / ledger.nav.cummax()).min()]
            )
            require(
                np.allclose(observed, raw[ix], atol=1e-10, rtol=1e-10),
                "独立现金核对失败",
            )
            proof.append(
                ledger.assign(
                    id=method,
                    scheme=ix,
                    begin=year,
                    day=h.day.to_numpy(),
                    n=h.n.to_numpy(),
                    w=h.w.to_numpy(),
                )
            )
    matrix = pd.concat(acc, ignore_index=True)
    table(dest / "scores.parquet", matrix)
    table(dest / "daily.parquet", pd.concat(proof, ignore_index=True))
    dump(
        dest / "audit.json",
        dict(
            grid=len(design),
            checks=len(proof),
            count=len(matrix),
            files={
                k: digest(dest / k)
                for k in (
                    "scores.parquet",
                    "designs.csv",
                    "quotas.npz",
                    "daily.parquet",
                )
            },
        ),
    )
    print(
        name,
        len(design),
        len(proof),
        len(matrix),
        round(perf_counter() - timer, 1),
        flush=True,
    )


def main():
    init()
    observed = evidence()
    table(DIR / "evidence.csv", observed)
    for name in ("past", "recent"):
        run(name, observed)


if __name__ == "__main__":
    main()
