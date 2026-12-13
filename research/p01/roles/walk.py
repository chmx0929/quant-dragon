"""按年扩展窗口重选，分别考察原 20,832 组和事后发现的窄邻域，不声称历史样本重新独立。"""

from __future__ import annotations

from copy import copy
from itertools import product
import numpy as np
import pandas as pd
from scipy.ndimage import uniform_filter1d

from research.concept_roles.rotation.common import (
    START,
    END,
    SIDE,
    POOLS,
    panel,
    window,
)
from .capture import DEST
from . import study, integrity, group, portfolio, frontier, stress

FOLDER = DEST / "walk"
YEARS = (2024, 2025, 2026)
LOWS = (4.5, 5.0, 5.25, 5.5, 5.75, 6.0, 6.25, 6.5, 7.0)
HIGHS = (8.5, 9.0, 9.25, 9.5, 9.75, 10.0, 10.5)
GAP = (0, 100, 200, 250, 300, 350, 400, 500, 950)
EXIT = (0, 8, 19, 39)


def local(x):
    plans = np.stack([stress.first(x, lo, hi) for lo, hi in product(LOWS, HIGHS)])
    confirm = np.tile(np.array(GAP, np.int32), (len(x.ids), 1))
    items = (*x.items[:3], plans, confirm, x.cue, x.cause, np.zeros(len(GAP), np.int32))
    idx = np.array(list(product(range(len(plans)), range(len(GAP)), EXIT)), np.int32)
    desc = pd.DataFrame(
        product(LOWS, HIGHS, GAP, EXIT), columns=["low", "high", "gap", "sell"]
    )
    return items, idx, desc


def simulate(x, kind):
    if kind == "local":
        items, idx, d = local(x)
    else:
        idx, d = study.keys(x)
        items = x.items
    results = [d]
    for y in YEARS:
        for setting, start, end in [
            ("train", START, str(y - 1) + "1231"),
            ("test", str(y) + "0101", min(str(y) + "1231", END)),
        ]:
            f = portfolio.batch(items, idx, *window(x.p, start, end), SIDE)
            m = pd.DataFrame(f, columns=portfolio.FIELDS)
            m["win"] = m.wins / m.closed.clip(lower=1)
            results.append(m.add_prefix(f"{setting}{y}_"))
    return pd.concat(results, axis=1)


def rate(data, key, year, smooth):
    terms = []
    yr = year - 2022
    ok = True
    for src in POOLS:
        z = data[src]
        count = z[key + "closed"].to_numpy()
        ok = (
            ok
            & (count >= yr * 12)
            & (z[key + "total"].to_numpy() > 0)
            & (z[key + "win"].to_numpy() >= 0.43)
        )
        g = (
            100 * np.log1p(z[key + "total"].clip(lower=-0.99)) / yr
            + 80 * (z[key + "win"] - 0.5)
            - 70 * z[key + "dd"]
            + 20 * z[key + "drop3"].clip(-0.5, 0.5)
        )
        terms.append(g.to_numpy())
    raw = 0.7 * np.min(terms, axis=0) + 0.3 * np.mean(terms, axis=0)
    if smooth:
        v = raw.reshape(len(LOWS), len(HIGHS), len(GAP), len(EXIT))
        for axis in range(3):
            v = uniform_filter1d(v, size=3, axis=axis, mode="nearest")
        raw = 0.4 * raw + 0.6 * v.ravel()
    return raw, ok


def choose(data, kind):
    rows = []
    picked = {}
    for year in YEARS:
        prefix = f"train{year}_"
        rating, ok = rate(data, prefix, year, kind == "local")
        k = (
            int(np.argmax(np.where(ok, rating, -np.inf)))
            if ok.any()
            else int(np.argmax(rating))
        )
        desc = data["peer"].iloc[k]
        opts = {
            key: desc[key]
            for key in (
                ["low", "high", "gap", "sell"] if kind == "local" else study.SPECS
            )
        }
        picked[year] = opts
        for src in POOLS:
            z = data[src].iloc[k]
            test = f"test{year}_"
            rows.append(
                dict(
                    kind=kind,
                    year=year,
                    source=src,
                    **opts,
                    score=rating[k],
                    eligible=ok.sum(),
                    train_total=z[prefix + "total"],
                    train_dd=z[prefix + "dd"],
                    train_win=z[prefix + "win"],
                    test_total=z[test + "total"],
                    test_dd=z[test + "dd"],
                    test_closed=z[test + "closed"],
                    test_win=z[test + "win"],
                    test_open=z[test + "end_open"],
                )
            )
    return rows, picked


def switching(x, selected):
    """只改变新发信号采用的参数。旧仓使用入场时冻结的退出法，不在元旦虚构清仓。"""
    obj = copy(x)
    obj.plan = x.plan.copy()
    obj.confirm = x.confirm.copy()
    obj.cue = x.cue.copy()
    obj.cause = x.cause.copy()
    rank = portfolio.tests_for(x, [(0, 25, 19)])[0, 0]
    for year, opts in selected.items():
        m = frontier.modified(x, opts["low"], opts["high"], int(opts["gap"]))
        i, j = window(x.p, f"{year}0101", min(f"{year}1231", END))
        ix = (x.ids[:, 0] >= i) & (x.ids[:, 0] < j)
        obj.plan[rank, i:j] = m.plan[rank, i:j]
        obj.confirm[ix, 25] = m.confirm[ix, 25]
        obj.cue[ix, 0, 19] = m.cue[ix, 0, int(opts["sell"])]
        obj.cause[ix, 0, 19] = m.cause[ix, 0, int(opts["sell"])]
    obj.items = (*x.items[:3], obj.plan, obj.confirm, obj.cue, obj.cause, x.items[-1])
    q = portfolio.single(obj, (0, 25, 19), *window(x.p, "20240101", END))
    integrity.audit_ledger(obj, (0, 25, 19), q)
    years = q.orders.signal.str[:4]
    q.orders["applied_sell"] = [int(selected[int(y)]["sell"]) for y in years]
    q.orders["reason"] = q.orders.apply(
        lambda v: v.reason.split("/")[0] if v.reason else "", axis=1
    )
    return q


def main():
    study.check_lock()
    FOLDER.mkdir(exist_ok=True)
    p = panel(END)
    a = portfolio.make_inputs(p, END)
    subjects = {
        src: portfolio.setup(p, a, group.registry(p, src), "standard") for src in POOLS
    }
    rows = []
    summary = []
    for kind in ("broad", "local"):
        data = {s: simulate(x, kind) for s, x in subjects.items()}
        records, picked = choose(data, kind)
        rows.extend(records)
        for src, df in data.items():
            df.to_parquet(FOLDER / f"{kind}_{src}.parquet", index=False)
        if kind == "local":
            for src, x in subjects.items():
                q = switching(x, picked)
                q.save(FOLDER / src)
                summary.append(q.metrics(src))
                for reference in ((0, 0, 0), (0, 25, 19)):
                    comp = portfolio.single(x, reference, *window(p, "20240101", END))
                    summary.append(comp.metrics(src + "-" + str(reference)))
                other = frontier.modified(x, 5.5)
                summary.append(
                    portfolio.single(
                        other, (0, 25, 19), *window(p, "20240101", END)
                    ).metrics(src + "-550")
                )
    pd.DataFrame(rows).to_csv(FOLDER / "by_year.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(summary).to_csv(
        FOLDER / "joined.csv", index=False, encoding="utf-8-sig"
    )
    print("yearly", len(rows), flush=True)


if __name__ == "__main__":
    main()
