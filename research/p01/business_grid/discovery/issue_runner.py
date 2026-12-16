"""提前知悉风险时重新形成候选。原封存档案与重算账户分开保存。"""

import argparse
from time import perf_counter
import numpy as np
import pandas as pd
from . import (
    bank,
    gross,
    guarded,
    issue_radar as rd,
    manual,
    menu_cases as mc,
    month_shuffle as ms,
    nested,
    nominal,
    reference,
    relearn as rl,
    utility,
)
from .common import init, dump, digest, table
from ..settings import require

DIR = rl.DIR / "issue"


def prices(days, codes, opening, mark):
    """仅在当前试验实例中同步前期换股价格，不写入封存账户。"""
    if days[0] >= "20220101":
        return opening, mark
    from . import early_settlement as es

    with np.load(nested.read(es.DIR / "past", "update.npz")) as changes:
        require(
            np.array_equal(changes["days"], days)
            and np.array_equal(changes["codes"], codes),
            "修订价格证券或日历不符",
        )
        cols = changes["swap"]
        op = opening.copy()
        m = mark.copy()
        op[:, cols] = changes["opening"]
        m[:, cols] = changes["mark"]
        return op, m


def control(b, dest, check):
    data = []
    tapes = []
    daily = []
    with gross.frictionless():
        account = manual.Account(b.a)
        rule = reference.set_control(account, "all")
        for year in range(2022, 2027):
            start = max(b.a.begin, b.a.begin + b.stamp(str(year) + "0101") - 1)
            h, o = gross.exact(account, rule, begin=start, keep_misses=True)
            sold = o[o.entry.ne("")]
            require(not b.a.risk.morning[sold.t + 1, sold.j].any(), "基准隔夜排除失效")
            data.append(dict(algo="online", begin=year, **gross.measure(h, o)))
            tapes.append(o.assign(algo="online", begin=year))
            daily.append(h.assign(algo="online", begin=year))
    results = utility.annotate(pd.DataFrame(data))
    if check:
        existing = pd.read_csv(guarded.DIR / "fixed/controls.csv")
        require(
            np.allclose(
                results[bank.DAILY], existing[bank.DAILY], rtol=1e-10, atol=1e-10
            ),
            "P01 基准不同",
        )
    table(dest / "control.csv", results)
    table(dest / "tape.parquet", pd.concat(tapes, ignore_index=True))
    table(dest / "daily.parquet", pd.concat(daily, ignore_index=True))


def changed(b, rows, flags, mask, original):
    x, y = mask
    p = b.a.p
    eligible = p.available & ~b.a.risk.all & ~flags[1][0]
    stats = dict(
        extra_signal=int((eligible & x).sum()), extra_open=int((eligible & y).sum())
    )
    picks = []
    sold = []
    for i, (r, s) in enumerate(flags, 1):
        plan = mc.route(b, rows, r | x)
        with mc.rebuilt(b, plan, r | x, s | y) as cur:
            saved = original[i - 1]
            if i == 2:
                stats.update(
                    choices=int((plan >= 0).sum()),
                    changed=int((plan != saved[0]).sum()),
                    accepted=int((cur.sold >= 0).sum()),
                    changed_buys=int(
                        ((saved[1] >= 0) & ((plan != saved[0]) | (cur.sold < 0))).sum()
                    ),
                )
                j, t = np.where(cur.sold >= 0)
                require(
                    not (
                        x[t + b.a.begin, plan[j, t]] | y[t + b.a.begin + 1, plan[j, t]]
                    ).any(),
                    "追加排除后仍成交",
                )
            picks.append(plan)
            sold.append(cur.sold)
    return np.stack(picks), np.stack(sold), stats


def generate(root, trial, selected, early):
    stage = rl.STAGES[0 if early else 1]
    tic = perf_counter()
    with nominal.data(early) as b:
        b.opening, b.mark = prices(b.dates, b.a.p.codes, b.opening, b.mark)
        rows = mc.rows(b)
        flags = ms.eligibility(b.a)
        base = [nominal.reference(early, k) for k in (1, 2, 3)]
        for i, extra in zip(
            selected,
            rd.exclusion(b.a.p, rd.DIR / trial, [rd.RULES[u] for u in selected]),
            strict=True,
        ):
            origin = rd.RULES[i].label
            dest = root / str(i) / stage
            dest.mkdir(parents=True, exist_ok=True)
            p, s, stats = changed(b, rows, flags, extra, base)
            if i == 0:
                require(
                    all(
                        np.array_equal(p[k], old[0]) and np.array_equal(s[k], old[1])
                        for k, old in enumerate(base)
                    ),
                    "初始风险不符",
                )
            keys = ["series.npz"]
            if not early:
                close, morning = flags[1]
                with mc.rebuilt(b, p[1], close | extra[0], morning | extra[1]) as cur:
                    control(cur, dest, i == 0)
                    keys.extend(["control.csv", "tape.parquet", "daily.parquet"])
            np.savez_compressed(
                dest / "series.npz",
                picks=p,
                sold=s,
                days=b.dates,
                codes=np.array(b.a.p.codes, dtype=str),
            )
            dump(
                dest / "audit.json",
                dict(
                    label=origin,
                    trial=trial,
                    source=digest(rd.DIR / trial / "audit.json"),
                    code=digest(__file__),
                    files={f: digest(dest / f) for f in keys},
                    **stats,
                ),
            )
            print(stage, i, origin, stats, round(perf_counter() - tic, 1), flush=True)


def load(sample, basis):
    with np.load(nested.read(sample, "series.npz")) as f:
        require(
            np.array_equal(f["days"], basis.days)
            and np.array_equal(f["codes"], basis.codes),
            "交易底稿错位",
        )
        op, mark = prices(basis.days, basis.codes, *basis.prices[-2:])
        updated = rl.Data((*basis.view[:4], op, mark), basis.book, basis.codes)
        return updated.replacing(list(zip(f["picks"], f["sold"], strict=True)))


def regrade(root, selected):
    tic = perf_counter()
    left, right = rl.raw(True), rl.raw(False)
    for i in selected:
        sample = root / str(i)
        a = load(sample / "past", left)
        b = load(sample / "recent", right)
        from . import catalog_speed

        with catalog_speed.faster():
            q, ballot = rl.replay(a, b, sample / "paths", original=(i == 0))
        scores = pd.read_csv(nested.read(sample / "recent", "control.csv"))
        print(
            i,
            rd.RULES[i].label,
            len(ballot),
            q.loc[(q.begin == 2022) & (q.algo == "b_r1104"), "equity"].iat[0],
            scores.equity.iat[0],
            round(perf_counter() - tic, 2),
            flush=True,
        )


def summarize(root, selected):
    tables = []
    times = []
    for i in selected:
        sample = root / str(i)
        data = pd.read_csv(nested.read(sample / "paths", "scores.csv"))
        ctrl = pd.read_csv(nested.read(sample / "recent", "control.csv"))
        q = pd.read_csv(
            nested.read(sample / "paths", "polls.csv"),
            keep_default_na=False,
            dtype={"update": str, "through": str},
        )
        tables.append(
            pd.concat([ctrl, data], ignore_index=True).assign(
                case=i, risk=rd.RULES[i].label
            )
        )
        times.append(q.assign(case=i, risk=rd.RULES[i].label))
    full = pd.concat(tables, ignore_index=True)
    label = full[
        (full.begin == 2022)
        & full.algo.isin(["online", "b_r1104", "b_r1140", "b_r8416"])
    ].pivot(index="case", columns="algo", values="equity")
    print(label.round(3).to_string(), flush=True)
    table(root / "comparison.csv", full)
    table(root / "switches.csv", pd.concat(times, ignore_index=True))
    dump(
        root / "audit.json",
        dict(
            count=len(full),
            methods=len(rl.PROFILES) + 1,
            files={k: digest(root / k) for k in ("comparison.csv", "switches.csv")},
        ),
    )


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("task", choices=["past", "recent", "grade", "summary", "all"])
    cli.add_argument(
        "--trial", choices=["checking", "initial", "complete"], default="complete"
    )
    cli.add_argument("--include", type=int, nargs="+")
    a = cli.parse_args()
    init()
    root = DIR / a.trial
    selected = a.include or list(range(len(rd.RULES)))
    if a.task in ("past", "all"):
        generate(root, a.trial, selected, True)
    if a.task in ("recent", "all"):
        generate(root, a.trial, selected, False)
    if a.task in ("grade", "all"):
        regrade(root, selected)
    if a.task in ("summary", "all"):
        summarize(root, selected)


if __name__ == "__main__":
    main()
