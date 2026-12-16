"""把分策略极值还原到参数与账户。逐个坐标独立在 CPU 上按开盘及收盘估值。"""

import argparse
import json
from time import perf_counter

import numpy as np
import pandas as pd
from numba import njit, prange

from . import by_strategy as ds, design, events, full_cross as fc, kernel, search
from .attribution import CORE
from . import halt, inside
from .settings import OUT, SIDE, check, csv, require

DIMS = ("stock_id", "buy_id", "sell_id")
KEYS = ("legacy", "pool", "gate", "sell")
MODES = halt.ACTIVE
CODE = {
    "full": "全期",
    "train": "前段",
    "balanced": "均衡",
    "risk": "限回撤",
    "dominant": "三项达标",
}
COUNTS = ("dominant_count", "training_count", "better_count")


@njit(cache=True)
def account(buy, sell, inputs, exits, mark, begin, cuts, side, path):
    """不用路径压缩、分段极值或 GPU 结果，按全部候选重新生成下一买入。"""
    args = inputs
    stop = args[9]
    plan = events.plan_one(buy, *args)
    nxt = events.next_fill(buy, plan, args[5], args[6], args[7], stop, begin)
    signals, aopen = args[0], exits[5]
    cash = peak = tr = mid = 1.0
    dd = n = w = early = pos = year25 = win25 = 0.0
    eid = nxt[0]
    last = begin
    while eid >= 0:
        t, j = signals[eid // 3]
        enter = t + eid % 3 + 1
        _, end, _ = events.first_exit(sell, eid, *exits)
        if end <= enter or enter < last or end > stop:
            return (np.nan, dd, tr, mid, n, w, early, pos, year25, win25)
        if len(path):
            path[last - begin : enter - begin] = cash
        qty = side / aopen[enter, j]
        nav = cash
        multiple = 1.0
        for d in range(enter, min(end + 1, stop)):
            multiple = qty * (side * aopen[d, j] if d == end else mark[d, j])
            nav = cash * multiple
            peak = max(peak, nav)
            dd = max(dd, 1 - nav / peak)
            if d <= cuts[0]:
                tr = nav
            if d <= cuts[1]:
                mid = nav
            if len(path):
                path[d - begin] = nav
        if end < stop:
            win = int(multiple > 1 + 1e-12)
            n += 1
            w += win
            if end <= cuts[0]:
                early += 1
                pos += win
            elif end <= cuts[1]:
                year25 += 1
                win25 += win
        cash = nav
        last = end + 1
        eid = nxt[end - begin]
    if len(path):
        path[last - begin :] = cash
    return cash, dd, tr, mid, n, w, early, pos, year25, win25


@njit(cache=True, parallel=True)
def accounts(buys, sells, inputs, exits, mark, begin, cuts, side, width):
    data = np.empty((len(buys), 10))
    navs = np.empty((len(buys), width))
    for h in prange(len(buys)):
        res = account(
            buys[h], sells[h], inputs, exits, mark, begin, cuts, side, navs[h]
        )
        for k in range(10):
            data[h, k] = res[k]
    return data, navs


def evaluate(x, buys, sells, daily=False, side=SIDE, start=None):
    a = x.a
    begin = start if start is not None else a.begin
    require(len(buys) == len(sells) and a.begin <= begin < a.stop, "复核参数或起点不符")
    result, navs = accounts(
        np.ascontiguousarray(buys, dtype=float),
        np.ascontiguousarray(sells, dtype=np.int32),
        x.buy_args,
        events.exit_args(x),
        a.p.mark,
        begin,
        a.cuts,
        side,
        (a.stop - begin) if daily else 0,
    )
    require(np.isfinite(result).all() and (result[:, 0] > 0).all(), "复核未通过")
    if daily:
        require(
            np.isfinite(navs).all() and np.array_equal(navs[:, -1], result[:, 0]),
            "日净值计算不符",
        )
    return result, navs


def parameters(data, b, s):
    i, j, k = (data[field].to_numpy(dtype=int) for field in DIMS)
    require(
        (i >= 0).all()
        and (i < len(fc.STOCKS)).all()
        and (j >= 0).all()
        and (j < len(b)).all()
        and (k >= 0).all()
        and (k < len(s)).all(),
        "非法参数号",
    )
    buy = b[j].copy()
    buy[:, 7:] = np.asarray(fc.STOCKS)[i]
    return buy, s[k]


def describe(data, b, s):
    buys, sells = parameters(data, b, s)
    result = data.reset_index(drop=True).copy()
    for name, values in zip(
        design.BUY_COLS + design.SELL_COLS,
        np.column_stack([buys, sells]).T,
        strict=True,
    ):
        if name in result:
            require(np.array_equal(result[name], values), "坐标解码不符")
        else:
            result[name] = (
                values
                if name in ("low", "high", "gap", "vol", "tail", "amt")
                else values.astype(int)
            )
    return result


def unpack(table, records, meta, b, s):
    count = meta["stocks"]
    require(
        len(records) == len({r["stock_id"] for r in records}) == count, "个股坐标重复"
    )
    require(meta["total"] == len(s) * len(b) * count, "名义计数未闭合")
    start, leave, _ = ds.categories(b, s)
    by = pd.DataFrame(
        {
            "legacy": np.repeat(b[start[:-1], 6].astype(int), len(leave) - 1),
            "pool": np.repeat(b[start[:-1], 0].astype(int), len(leave) - 1),
            "gate": np.repeat(b[start[:-1], 1].astype(int), len(leave) - 1),
            "sell": np.tile(np.arange(len(leave) - 1), len(start) - 1),
            "total": (
                np.diff(start).astype("int64")[:, None] * np.diff(leave) * count
            ).ravel(),
        }
    )
    for j, col in enumerate(COUNTS):
        by[col] = table["counts"][:, :, j].ravel()
        require(
            by[col].sum() == meta["counts"][j] == sum(r["counts"][j] for r in records),
            "策略计数不闭合",
        )
    require(
        by.total.sum() == meta["total"]
        and len(by.drop_duplicates(list(KEYS))) == np.prod(ds.DIMS),
        "漏计策略",
    )
    families = []
    for j, choice in enumerate(search.NAMES):
        w = by.copy()
        w["choice"] = choice
        for col in ("stock", "buy", "sell"):
            w[col + "_id"] = table[col][:, :, j].ravel()
        w["score"] = table["score"][:, :, j].ravel()
        ok = w.buy_id >= 0
        require((w.loc[~ok, "score"] == ds.SENTINELS[j]).all(), "空极值坐标异常")
        w = w[ok].copy()
        if choice == "balanced":
            w["score"] = np.log(w["score"])
        families.append(w)
    seq = []
    for r in records:
        for choice in search.NAMES:
            if r[choice] is None:
                continue
            score, bi, si = r[choice]
            seq.append(
                [
                    r["stock_id"],
                    bi,
                    si,
                    choice,
                    score,
                    r["paths"],
                    r["evaluated"],
                    r["total"],
                    *r["counts"],
                ]
            )
    stocks = pd.DataFrame(
        seq, columns=[*DIMS, "choice", "score", "paths", "evaluated", "total", *COUNTS]
    )
    q = pd.concat(families, ignore_index=True)
    require(
        len(q[q.choice == "full"]) == len(by)
        and len(stocks[stocks.choice == "full"]) == count,
        "最优参数缺失",
    )
    return q, stocks


def select(data, groups=("choice",)):
    fields = [*groups, "score", *DIMS]
    asc = [True] * len(groups) + [False, True, True, True]
    return (
        data.sort_values(fields, ascending=asc, kind="stable")
        .drop_duplicates(list(groups))
        .reset_index(drop=True)
    )


def checked(x, q, stocks, b, s):
    coords = (
        pd.concat([q[list(DIMS)], stocks[list(DIMS)]])
        .drop_duplicates()
        .reset_index(drop=True)
    )
    values, _ = evaluate(x, *parameters(coords, b, s))
    for j, col in enumerate(kernel.FIELDS):
        coords[col] = values[:, j] if j < 4 else values[:, j].astype(np.int16)
    coords["win"] = coords.w / np.maximum(coords.n, 1)
    coords["r25"] = coords.screen / coords.train - 1
    coords["r26"] = coords.equity / coords.screen - 1
    coords["later"] = coords.equity / coords.train - 1
    base = pd.read_csv(OUT / "fixed.csv").set_index("mode").loc["online"]

    def enrich(part):
        part = part.merge(coords, on=list(DIMS), how="left", validate="many_to_one")
        part.insert(0, "mode", x.mode)
        v = part[list(kernel.FIELDS)].to_numpy(float)
        for kind, outcome in zip(search.NAMES, search.scores(v, base), strict=True):
            use = part.choice == kind
            require(
                np.allclose(
                    part.loc[use, "score"].to_numpy(),
                    outcome[use],
                    rtol=1e-10,
                    atol=1e-11,
                ),
                f"{kind} 的得分未通过逐日检验",
            )
        return describe(part, b, s)

    fam, stk = enrich(q), enrich(stocks)
    best = select(fam)
    cmp = select(stk)
    require(
        best.choice.equals(cmp.choice)
        and np.allclose(best.score, cmp.score, atol=1e-12, rtol=1e-12)
        and best[list(DIMS)].equals(cmp[list(DIMS)].astype(best[list(DIMS)].dtypes)),
        "两侧汇总极值不符",
    )
    return fam, stk, best, len(coords)


def extract(a, mode, inspection=False):
    tic = perf_counter()
    table, records, meta = ds.load_complete(
        ("inspection_" if inspection else "") + mode
    )
    require(
        meta["mode"] == mode and (inspection or meta["stocks"] == len(fc.STOCKS)),
        "未跑完",
    )
    x = inside.tape(a, mode, stock=True)
    b, s = design.grid("strategy")
    q, stocks = unpack(table, records, meta, b, s)
    fam, stk, best, n = checked(x, q, stocks, b, s)
    print(mode, n, "checked", round(perf_counter() - tic, 1), flush=True)
    print(
        best[
            ["choice", *DIMS, "equity", "dd", "n", "win", "train", "r25", "r26"]
        ].to_string(index=False),
        flush=True,
    )
    if not inspection:
        folder = ds.LAYERS / mode
        fam.to_parquet(folder / "families.parquet", index=False)
        stk.to_parquet(folder / "stocks.parquet", index=False)
        clean = best.drop(columns=["total", *COUNTS]).copy()
        clean.to_csv(folder / "verified.csv", index=False, encoding="utf-8-sig")
        stk.to_csv(folder / "stocks.csv", index=False, encoding="utf-8-sig")
        by = select(fam, ("legacy", "gate", "sell", "choice"))
        by = by.drop(columns=["total", *COUNTS]).merge(
            fam.loc[fam.choice == "full"]
            .groupby(["legacy", "gate", "sell"])[["total", *COUNTS]]
            .sum()
            .reset_index(),
            on=["legacy", "gate", "sell"],
            how="left",
            validate="many_to_one",
        )
        by.to_csv(folder / "rules.csv", index=False, encoding="utf-8-sig")
        require(
            len(by[by.choice == "full"])
            == len(design.SELLS) * (len(design.LEGACY) + len(design.GATES)),
            "策略对缺漏",
        )
        (folder / "verified.json").write_text(
            json.dumps(
                {
                    "mode": mode,
                    "version": meta["version"],
                    "coordinates": n,
                    "time": perf_counter() - tic,
                    "families": len(fam),
                    "stocks": len(stk),
                    "rules": len(by),
                },
                indent=2,
            ),
            encoding="utf8",
        )
    return best


def collect(modes):
    reports, rows = [], []
    for mode in modes:
        folder = ds.LAYERS / mode
        info = json.loads((folder / "summary.json").read_bytes())
        chk = json.loads((folder / "verified.json").read_bytes())
        require(
            chk["version"] == info["version"] and chk["mode"] == mode, "校验版本不一致"
        )
        reports.append(pd.read_csv(folder / "verified.csv"))
        rows.append(
            {
                "mode": mode,
                "stocks": info["stocks"],
                "total": info["total"],
                "evaluated": info["evaluated"],
                "checked": chk["coordinates"],
                **dict(zip(COUNTS, info["counts"], strict=True)),
            }
        )
    csv("cross_best.csv", pd.concat(reports, ignore_index=True))
    csv("cross_totals.csv", pd.DataFrame(rows))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--modes", nargs="+", choices=MODES, default=CORE)
    ap.add_argument("--inspection", action="store_true")
    ap.add_argument("--collect", action="store_true")
    opt = ap.parse_args()
    check()
    if opt.collect:
        collect(opt.modes)
        return
    a = events.assets()
    events.with_book(a, "base")
    for m in opt.modes:
        extract(a, m, opt.inspection)


if __name__ == "__main__":
    main()
