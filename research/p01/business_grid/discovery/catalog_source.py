"""四种归属、全部入场卖出坐标及三种风险口径的可复用底稿。"""

import argparse
from time import perf_counter
from types import SimpleNamespace
import numpy as np
import pandas as pd
from . import (
    exits,
    guarded,
    lagged,
    links,
    month_shuffle as ms,
    nested,
    nominal,
    panel,
    recipes,
    relearn as rl,
)
from ..settings import require
from .common import init, digest, dump, table

DIR = rl.DIR / "universe"
MODES = ("priority", "agree", "clear", "backed")


def choose(b, screen, root, early, verify=True):
    total = 0
    a = b.a
    shape = (len(recipes.coordinates()), b.size[1])
    selected = np.full((3, len(MODES), *shape), -1, np.int16)
    samples = {}
    stamp = perf_counter()
    with lagged.alternate(a):
        for t, end in links.blocks(a.p):
            frame = panel.block(a, t)
            x = panel.aligned(a, frame, "priority")
            vals = frame.loc[x.index]
            days = x.t.to_numpy(int)
            cols = x.j.to_numpy(int)
            require(
                (np.diff(days) >= 0).all()
                and ((np.diff(days) > 0) | (np.diff(cols) > 0)).all(),
                "首选顺序不确定",
            )
            require(
                (b.tags.theme[days, cols] == x.theme).all()
                and (b.tags.wave[days, cols] == vals.wave).all(),
                "归属条件未对齐",
            )
            quality, themes = recipes.filters(x)
            scores = recipes.ranks(x)
            styles = recipes.shapes(x)
            require(np.isfinite(scores).all(), "买点排名缺项")
            for j, mode in enumerate(MODES):
                flags = panel.basic(vals, mode).to_numpy()
                for k, (close, _) in enumerate(screen):
                    mask = flags & ~close[days, cols]
                    result = recipes.select(
                        days[mask],
                        cols[mask],
                        styles[mask],
                        quality[mask],
                        themes[mask],
                        scores[mask],
                        t,
                        end,
                    )
                    selected[k, j, :, t - a.begin : end - a.begin] = result
                    key = f"{k}/{mode}"
                    samples[key] = samples.get(key, 0) + int(mask.sum())
            total += len(x)
            if (t - a.begin) % (links.CHUNK * 5) == 0:
                print(
                    "block",
                    early,
                    t,
                    end,
                    total,
                    round(perf_counter() - stamp, 2),
                    flush=True,
                )
    if verify:
        basis = guarded.DIR / ("entries_past" if early else "entries_lagged") / "all"
        for j, mode in enumerate(MODES):
            stored = np.load(basis / mode / "selected.npy", mmap_mode="r")
            require(
                np.array_equal(selected[1, j], stored),
                "完整可交易候选与已计算结果不一致 " + mode,
            )
    np.save(root / "picks.npy", selected)
    print(
        "menu",
        selected.shape,
        total,
        samples,
        round(perf_counter() - stamp, 2),
        flush=True,
    )
    return selected


def offers(b, selected, screen, root):
    a = b.a
    book = exits.arrays(a)
    quotes = book.quotes
    n = len(b.dates)
    h = len(a.p.codes)
    status = np.full((3, n, h + 1), -1, dtype=np.int32)
    gates = np.full((3, n, h + 1), 100, np.int8)
    cell = np.zeros((n, h), dtype=bool)
    for i in range(3):
        for t in range(n - 1):
            j = selected[i, :, :, t].ravel()
            ids = j[j >= 0]
            cell[t, ids] = True
    t, j = np.where(cell)
    u = t + a.begin
    k = u + 1
    gap = quotes.gap[k, j]
    use = gap < max(recipes.GAPS)
    t, j, u, k, gap = (v[use] for v in (t, j, u, k, gap))
    require(
        (quotes.buy[k, j] & a.p.available[u, j] & ~a.risk.all[u, j]).all()
        and not a.risk.morning[k, j].any(),
        "候选成交资格发生变化",
    )
    events = np.column_stack([u, j, b.tags.theme[u, j], b.tags.wave[u, j]]).astype(
        np.int32
    )
    require((events >= 0).all() and (a.p.seasoned[k, j]).all(), "缺少联动或资质")
    levels = np.searchsorted(recipes.GAPS, gap, side="right")
    for p, (close, morning) in enumerate(screen):
        allowed = ~close[u, j] & ~morning[k, j]
        status[p, t[allowed], j[allowed]] = np.flatnonzero(allowed)
        gates[p, t[allowed], j[allowed]] = levels[allowed]
    rules = exits.grid()
    sale = exits.dates(events, exits.spec_array(rules), book.state)
    require((sale > k[:, None]).all() and (sale <= a.stop).all(), "T+1 卖点有误")
    sale -= a.begin
    np.save(root / "sales.npy", sale)
    np.savez_compressed(
        root / "events.npz",
        status=status,
        levels=gates,
        events=events,
        days=b.dates,
        market=b.tags.gates,
        codes=np.array(a.p.codes, dtype=str),
    )
    table(root / "exits.csv", rules)
    print("exits", len(events), len(rules), flush=True)
    return SimpleNamespace(
        picks=selected,
        status=status,
        levels=gates,
        market=b.tags.gates,
        sold=sale,
        days=b.dates,
        codes=np.array(a.p.codes, dtype=str),
    )


def plans(z, spec):
    modes = pd.Index(MODES).get_indexer(spec["mode"])
    require(
        (modes >= 0).all() and spec.entry.between(0, z.picks.shape[2] - 1).all(),
        "买点越界",
    )
    code = spec.entry.to_numpy()
    cap = spec.cap.to_numpy()
    sell = spec.sell.to_numpy()
    allowed = z.market[spec.market.to_numpy()]
    days = np.arange(len(z.days))
    out = []
    for k in range(3):
        q = z.picks[k, modes, code]
        q[~allowed] = -1
        ids = z.status[k, days, q]
        levels = z.levels[k, days, q]
        ok = (ids >= 0) & (levels <= cap[:, None])
        a, t = np.nonzero(ok)
        sold = np.full_like(q, -1)
        sold[a, t] = z.sold[ids[a, t], sell[a]]
        require(
            (q[a, t] >= 0).all() and (sold[a, t] >= t + 2).all(), "空成交或同日卖出"
        )
        out.append((q, sold))
    return out


def compare(tapes, early):
    for k, (p, s) in enumerate(tapes, 1):
        orig = nominal.reference(early, k)
        require(
            np.array_equal(orig[0], p) and np.array_equal(orig[1], s),
            "原 576 套方案重建存在差异",
        )


def load(path):
    with np.load(nested.read(path, "events.npz")) as z:
        state = {k: z[k] for k in ("status", "levels", "market", "days", "codes")}
    return SimpleNamespace(
        **state,
        picks=np.load(nested.read(path, "picks.npy"), mmap_mode="r"),
        sold=np.load(nested.read(path, "sales.npy"), mmap_mode="r"),
    )


def generate(early, trial, case):
    tic = perf_counter()
    root = DIR if case == 0 else DIR / (trial + "_" + str(case))
    root = root / rl.STAGES[0 if early else 1]
    root.mkdir(parents=True, exist_ok=True)
    with nominal.data(early) as b:
        flags = ms.eligibility(b.a)
        if case:
            from . import issue_radar as rd

            x, y = next(rd.exclusion(b.a.p, rd.DIR / trial, [rd.RULES[case]]))
            flags = [(c | x, m | y) for c, m in flags]
        readout = choose(b, flags, root, early, case == 0)
        tape = offers(b, readout, flags, root)
        results = plans(tape, b.book)
        if case == 0:
            compare(results, early)
        else:
            from . import issue_runner as ir

            folder = ir.DIR / trial / str(case) / root.name
            with np.load(nested.read(folder, "series.npz")) as ref:
                require(
                    all(
                        np.array_equal(p, ref["picks"][i])
                        and np.array_equal(s, ref["sold"][i])
                        for i, (p, s) in enumerate(results)
                    ),
                    "附加过滤后复算不符",
                )
        table(
            root / "markets.csv",
            pd.DataFrame({"market": recipes.markets(b.a.market)[0]}),
        )
        table(root / "recipes.csv", recipes.coordinates())
        files = [
            "events.npz",
            "sales.npy",
            "picks.npy",
            "exits.csv",
            "markets.csv",
            "recipes.csv",
        ]
        dump(
            root / "audit.json",
            dict(
                early=early,
                case=case,
                trial=trial,
                elapsed=round(perf_counter() - tic, 2),
                source=digest(__file__),
                files={k: digest(root / k) for k in files},
            ),
        )
        print("validated", early, b.size[0], round(perf_counter() - tic, 2), flush=True)


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("stage", choices=rl.STAGES)
    cli.add_argument("--case", type=int, default=0)
    cli.add_argument("--trial", default="complete")
    args = cli.parse_args()
    init()
    generate(args.stage == "past", args.trial, args.case)


if __name__ == "__main__":
    main()
