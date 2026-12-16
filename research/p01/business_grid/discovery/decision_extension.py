"""双分支方法的延伸段。主段重新校验，延伸段重新收盘选票。"""

import argparse
from datetime import datetime
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import numpy as np
import pandas as pd

from . import (
    bank,
    continuation as cb,
    decision_manual as dm,
    decision_review as dr,
    decision_set as ds,
    factors,
    forward_choices as fc,
    forward_replay as fr,
    forward_source as fs,
    labels,
    line_menu as lm,
    line_verify as lv,
    nested,
    panel,
    period_bank as pb,
    prior_grid as pg,
    rank_extension as ext,
    reversal_base as rb,
)
from .common import init, table, dump, digest
from ..settings import require


DIR = ds.DIR / "extension"
LOCK = DIR / "locked.json"
HIST = dr.DIR / "base"
DAILY = dm.DIR / "base"
NAMES = ("X0", "X3", "X66", "X117", "X120", "X473")
COLUMNS = ("branch", "line", "market", "cap", "sell")


def research_plan():
    methods = (
        pd.read_csv(nested.read(HIST, "methods.csv")).set_index("algo").loc[list(NAMES)]
    )
    indexes = sorted(set(methods.yes) | set(methods.no))
    sides = pd.read_csv(nested.read(HIST, "sides.csv")).set_index("side").loc[indexes]
    require(
        sides.branch.isin([0, 1, 2, 3]).all()
        and sides.market.eq(33).all()
        and methods.state.isin([1, 2, 18]).all(),
        "未登记分支",
    )
    return methods, sides


def freeze():
    ext.freeze()
    dependencies = [
        "decision_extension.py",
        "DECISION_EXTENSION.md",
        "decision_set.py",
        "decision_review.py",
        "decision_manual.py",
        "reversal_base.py",
        "line_menu.py",
        "line_verify.py",
        "pair_thresholds.py",
        "line_index.py",
        "forward_panel.py",
        "factors.py",
        "panel.py",
        "manual.py",
        "rank_extension.py",
        "continuation.py",
        "recipes.py",
        "labels.py",
        "tradepack.py",
        "exits.py",
        "gross.py",
    ]
    files = {k: digest(Path(__file__).parent / k) for k in dependencies}
    files["parent"] = digest(ext.LOCK)
    for label, root, names in [
        ("history", HIST, ["methods.csv", "sides.csv", "recent_2.npz"]),
        ("account", DAILY, ["daily.parquet", "all.parquet"]),
    ]:
        for name in names:
            files[label + "/" + name] = digest(nested.read(root, name))
    methods, sides = research_plan()
    plan = dict(
        asof=fs.LAST,
        methods=methods.T.to_dict("list"),
        sides={str(i): [int(v[k]) for k in COLUMNS] for i, v in sides.iterrows()},
        files=files,
    )
    if LOCK.exists():
        old = json.loads(LOCK.read_bytes())
        old.pop("timestamp")
        require(old == plan, "封存条件变动")
    else:
        dump(LOCK, dict(timestamp=datetime.now(cb.TZ).isoformat(), **plan))
    print("locked", digest(LOCK), flush=True)


def stock(a, frame, sides):
    # 不传递任何未来开盘、卖出或持仓字段。
    x = panel.aligned(a, frame, "priority").copy()
    x["agreed"] = frame.loc[x.index, "agree"].to_numpy()
    t = x.t.to_numpy(int)
    j = x.j.to_numpy(int)
    x["intra"] = t - a.begin
    dates = a.p.days[a.begin : a.stop]
    require(
        len(x) > 0
        and t.min() >= a.begin
        and t.max() < a.stop
        and (np.diff(t * len(a.p.codes) + j) > 0).all(),
        "追加行顺序有误",
    )
    z = SimpleNamespace(points=x, days=dates)
    valid, score = rb.stocks(z)
    flags = np.zeros((4, len(t)), np.int32)
    fixed = lv.scaled(a.p.close, 100) * lv.scaled(a.p.factor, 10000)
    menu = lm.windows()
    px = a.p.adj
    amount = a.p.amount
    for w in range(5, 21):
        bit = 1 << (w - 5)
        if not (menu.iloc[sides.line]["mask"].to_numpy() & bit).any():
            continue
        with np.errstate(invalid="ignore", divide="ignore"):
            avg = factors.roll(px, w)
            ret = factors.ratio(px[t, j], px[t - w, j]).astype(np.float32)
            prev = factors.ratio(px[t - 1, j], px[t - w, j]).astype(np.float32)
            now = factors.ratio(px[t, j], avg[t, j]).astype(np.float32)
            before = factors.ratio(px[t - 1, j], avg[t - 1, j]).astype(np.float32)
            vol = (amount[t, j] / factors.roll(amount, w)[t, j]).astype(np.float32)
        now[np.abs(now) < 1e-10] = 0
        flags[0, (ret - x.r1.to_numpy()) < -8.0] |= bit
        flags[1, prev < -8.0] |= bit
        flags[2, (now > 0) & (before < 4) & (vol > 1.75)] |= bit
        available, previous, current = lv.crossing(fixed, t, j, w)
        flags[3, available & (previous <= 0) & (current > 0)] |= bit
    idx = np.full((len(sides), len(dates)), -1, np.int32)
    for branch in range(4):
        loc = np.flatnonzero(sides.branch.to_numpy() == branch)
        opts = menu.iloc[sides.line.to_numpy()[loc]]
        idx[loc] = rb.choices(z, flags[branch], score[branch], valid[branch], opts)
    gate = ds.li.markets(a.market)[1]
    ids = np.where(gate[sides.market.to_numpy()], idx, -1)
    return np.where(ids >= 0, j[ids], -1).astype(np.int16)


def build(b, frame, first):
    a = b.a
    methods, sides = research_plan()
    with np.load(nested.read(HIST, "recent_2.npz")) as old:
        dates, p, s = old["day"], old["p"][sides.index], old["s"][sides.index]
        original = old["routes"]
    seam = len(dates)
    offset = first - a.begin
    require(
        np.array_equal(dates, b.dates[:seam])
        and seam - offset == 30
        and dates[-1] == fs.LAST,
        "接续首尾日期不符",
    )
    live = stock(a, frame, sides)
    require(
        np.array_equal(live[:, offset:seam], p[:, offset:]),
        "主段最后30个收盘发生变化 "
        + str(int((live[:, offset:seam] != p[:, offset:]).sum())),
    )
    live[:, :offset] = p[:, :offset]
    b.tags.series = live
    spec = b.book.iloc[sides.expert].reset_index(drop=True)
    for key in ["market", "cap", "sell"]:
        spec[key] = sides[key].to_numpy()
    candidate = cb.with_prices(a, b.tags, spec)
    require(
        np.array_equal(np.minimum(candidate.sold[:, : seam - 1], seam), s[:, :-1]),
        "接续改变已知卖点",
    )
    m = a.market
    advance = m.advance.to_numpy()
    band = ds.pt.switch(advance >= 0.59, advance < 0.49)
    view = np.vstack([bank.states(m).to_numpy(bool).T, band])
    states = view[methods.state.to_numpy()]
    ids = np.where(
        states, methods.yes.to_numpy()[:, None], methods.no.to_numpy()[:, None]
    )
    loc = pd.read_csv(HIST / "methods.csv").set_index("algo")
    require(
        np.array_equal(ids[:, :seam], original[loc.index.get_indexer(methods.index)]),
        "主段状态不同",
    )
    routes = np.searchsorted(sides.index, ids).astype(np.int32)
    story = []
    for i, k in enumerate(methods.index):
        for u in range(offset, len(advance)):
            side = routes[i, u]
            j = live[side, u]
            story.append(
                dict(
                    algo=k,
                    day=b.dates[u],
                    state=int(methods.state.iat[i]),
                    advance=advance[u],
                    above20=m.m_ma20.iat[u],
                    first=bool(states[i, u]),
                    side=int(ids[i, u]),
                    code=a.p.codes[j] if j >= 0 else "",
                )
            )
    table(a.dest / "decisions.csv", pd.DataFrame(story))
    return candidate, routes


def history(name, year):
    return [
        f[(f.algo == name) & (f.begin == year)]
        for f in (pd.read_parquet(DAILY / k) for k in ("daily.parquet", "all.parquet"))
    ]


def replay(b, routes):
    seam = b.stamp(fs.LAST)
    results = []
    tickets = []
    days = []
    for i, name in enumerate(NAMES):
        for year in (2022, 2023, 2024, 2025, 2026, 0):
            start = max(0, b.stamp(str(year) + "0101") - 1) if year else seam
            h, o = b.recheck(routes[i], start=start, miss=True)
            if year:
                with patch.object(cb, "history", history):
                    cb.verify_prefix(h, o, name, year)
            tail = h[h.day >= fs.LAST].copy()
            tail["total"] = tail.nav
            tail["nav"] = tail.nav / tail.nav.iat[0]
            rows = (
                o[
                    (o.signal >= fs.LAST)
                    | (o.entry.ne("") & (o.exit.eq("") | o.exit.gt(fs.LAST)))
                ]
                if len(o)
                else None
            )
            n = w = 0
            if rows is not None and len(rows):
                ext.verify_deals(b, rows)
                n = int(rows.exit.gt(fs.LAST).sum())
                w = int((rows.net > 0).sum())
                require(n >= w, "接续胜率错误")
                tickets.append(rows.assign(algo=name, begin=year))
            require(n == tail.sells.iloc[1:].sum(), "卖出笔数不符")
            dd = (1 - tail.nav / tail.nav.cummax()).max()
            results.append(
                dict(
                    algo=name,
                    begin=year,
                    n=n,
                    w=w,
                    win=w / n if n else np.nan,
                    equity=tail.nav.iat[-1],
                    dd=dd,
                    sessions=len(tail) - 1,
                    full=tail.total.iat[-1],
                )
            )
            days.append(tail.assign(algo=name, begin=year))
    dest = b.a.dest
    tx = (
        pd.concat(tickets, ignore_index=True)
        if tickets
        else pd.DataFrame(columns=["algo", "signal", "entry", "exit", "begin"])
    )
    table(dest / "orders.parquet", tx)
    table(dest / "daily.parquet", pd.concat(days, ignore_index=True))
    table(dest / "comparison.csv", pd.DataFrame(results))
    fr.record(b.a, tx)
    print("plans", len(tx), int(tx.entry.ne("").sum()), flush=True)
    return bool(tx.entry.ne("").any())


def run(last, dry=False):
    if not dry:
        freeze()
    with patch.object(cb, "DIR", DIR / ("validation" if dry else "results")):
        a, cfg, by, source = cb.build(last)
    first = a.cut - 29
    with pb.assets(False) as b:
        cb.risks(a, b, by, cfg)
        frame = fc.join(a, first)
        with (
            patch.object(labels, "END", last),
            patch.object(labels, "quotes", pg.padded),
        ):
            all_rules = cb.compose(a, b, first, frame)
            reduced, routes = build(all_rules, frame, first)
            proof = replay(reduced, routes)
    base = cb.DIR / last
    other = json.loads((base / "audit.json").read_bytes())
    require(
        other["source"] == digest(source / "source/complete.json")
        and other["locked"] == digest(cb.LOCK)
        and other["through"] == last,
        "接续日源不同",
    )
    ctrl = pd.read_csv(nested.read(base, "comparison.csv"))
    compare = pd.concat(
        [ctrl[ctrl.algo == "online"], pd.read_csv(a.dest / "comparison.csv")],
        ignore_index=True,
    )
    table(a.dest / "against_online.csv", compare)
    files = [
        "orders.parquet",
        "daily.parquet",
        "comparison.csv",
        "against_online.csv",
        "decisions.csv",
        "selected.csv",
        "effective_risks.csv",
        "seam_risk.csv",
    ]
    if proof:
        files.extend(["proof.parquet", "ledger.csv"])
    dump(
        a.dest / "audit.json",
        dict(
            source=other["source"],
            through=last,
            locked=digest(LOCK) if not dry else "validation",
            files={name: digest(a.dest / name) for name in files},
        ),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--last", choices=["20261215", "20261216"])
    parser.add_argument("--dry", action="store_true")
    args = parser.parse_args()
    init()
    require(not args.dry or args.last == "20261215", "只在旧数据做完整性验证")
    if not args.last:
        freeze()
    else:
        run(args.last, args.dry)


if __name__ == "__main__":
    main()
