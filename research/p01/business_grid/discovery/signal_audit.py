"""按独立实现重放早期优选、事后候选及相同统计量的策略，核对持仓和截点。"""

from time import perf_counter
from hashlib import sha256
import numpy as np
import pandas as pd
from . import (
    bank,
    nested,
    rank_changes as rc,
    rank_train as tr,
    relearn as rl,
    signal_history as sh,
    signal_ranks as sr,
    signal_switch as sw,
    signal_transfer as st,
)
from .common import init, table, digest, dump
from ..settings import require

DIR = st.DIR / "audit"
TESTS = (2779409, 2783945, 2788481, 2793017, 666260)
ATTEND = (
    0,
    891361,
    1090275,
    2779409,
    666260,
    2866841,
    2977236,
    2977488,
    2940593,
    2761264,
    3015775,
    1096888,
)


def panel():
    z = pd.read_csv(nested.read(st.DIR, "choices.csv"))
    values = list(dict.fromkeys([*z.serial, *TESTS]))
    return st.coordinates(values)


def route(x, supply, q, first, stop):
    days = x.days[:stop]
    plan, large = sw.direct(supply, q.rank_id, q.gate, q.policy)
    plan, large = plan[:stop], large[:stop]
    wealth = tr.simulate(plan[None], large[None], *x.prices, first, stop)
    stats = bank.summarize(wealth).iloc[0]
    receipt = rc.recheck(
        plan, large, x.prices, first, days, x.codes, stats[bank.DAILY].to_numpy(float)
    )
    history = pd.DataFrame(receipt)
    table = pd.DataFrame(
        dict(
            day=days[first:],
            expert=plan[first:],
            full=large[first:],
            nav=wealth[0][0],
            n=wealth[1][0],
            w=wealth[2][0],
        )
    )
    return stats, history, table


def clocks(stage, x, supply):
    obs = sh.load(stage)
    ids = np.unique(np.linspace(0, len(obs["points"]) - 1, 8, dtype=int))
    past = stage == "past"
    old = None if past else sh.original(True)
    samples = []
    for k in ids:
        start = int(obs["points"][k])
        end = start if start else -1
        through = obs["cutoffs"][k]
        require(
            through <= x.days[start] and (end >= 0 or through == "20211231"),
            "读到时点后",
        )
        if end < 0:
            continue
        # 已由上一段计入的观察随窗口逐日退出，末端截断后重新评价。
        n = 0 if past else len(old.days)
        stages = [(x, 0)] if past else [(old, 0), (x, n)]
        values = []
        for source, offset in stages:
            bar = min(len(source.days), end + n - offset + 1)
            terms = []
            for p, s in source.view[3]:
                sold = np.where(s[:, :bar] >= bar, bar, s[:, :bar])
                local = p[:, :bar]
                sold[:, -1] = -1
                price = source.prices[-2][:bar]
                mark = source.prices[-1][:bar]
                price0 = np.zeros_like(local, dtype=float)
                ratio = np.ones_like(price0)
                i, t = np.nonzero(sold >= 0)
                price0[i, t] = price[t + 1, local[i, t]]
                use = sold[i, t] < bar
                j, u = i[use], t[use]
                ratio[j, u] = price[sold[j, u], local[j, u]] / price0[j, u]
                terms.append(
                    sh.measure(
                        local,
                        sold,
                        price0,
                        ratio,
                        mark,
                        offset,
                        np.array([end + n]),
                        np.array(sh.WINDOWS),
                    )[0]
                )
            values.append(np.stack(terms, axis=1))
        z = sum(values)
        if len(values) > 1:
            z[..., 8] = np.minimum(values[0][..., 8], values[1][..., 8])
        require(
            np.allclose(z, obs["metrics"][k], rtol=1e-12, atol=1e-12), "截断观察不一致"
        )
        ids1, good, _ = sr.leaders(z, x.book)
        require(
            np.array_equal(ids1, supply[1][:, k])
            and np.array_equal(good, supply[2][:, k]),
            "截断名次变化",
        )
        samples.append(
            dict(
                stage=stage,
                cut=through,
                signals=int(z[:, 1, :, 0].sum()),
                ranks=ids1.size,
            )
        )
    return pd.DataFrame(samples)


def main():
    init()
    tic = perf_counter()
    methods = panel()
    summary = []
    receipts = []
    daily = []
    cases = []
    for stage, src, years in zip(
        rl.STAGES, (st.PAST, st.RECENT), sw.YEARS, strict=True
    ):
        x = sh.original(stage == "past")
        supply = sw.load(stage, x)
        cases.append(clocks(stage, x, supply))
        saved = st.read(src)
        for y, year in enumerate(years):
            first = max(0, int(x.days.searchsorted(str(year) + "0101")) - 1)
            for h in methods.itertuples():
                z, o, q = route(x, supply, h, first, len(x.days))
                old = saved[h.serial, y]
                require(
                    np.allclose(old, z[bank.DAILY], atol=1e-11, rtol=1e-11),
                    "核对者与批量结果不同",
                )
                item = dict(serial=h.serial, begin=year)
                trades = o[o.entry.ne("")] if len(o) else o
                summary.append(
                    dict(
                        **item,
                        **z.to_dict(),
                        trades=sha256(trades.to_csv(index=False).encode()).hexdigest()[
                            :20
                        ],
                        equity_series=sha256(q.nav.to_numpy().tobytes()).hexdigest()[
                            :20
                        ],
                    )
                )
                if len(o):
                    receipts.append(o.assign(**item))
                daily.append(q.assign(**item))
            print(stage, year, len(summary), round(perf_counter() - tic, 2), flush=True)
    summary = pd.DataFrame(summary)
    ledgers = pd.concat(receipts, ignore_index=True)
    for title, data in (
        ("daily.parquet", pd.concat(daily, ignore_index=True)),
        ("ledger.parquet", ledgers),
        ("scores.csv", summary),
        ("methods.csv", methods),
        ("prefix.csv", pd.concat(cases, ignore_index=True)),
    ):
        table(DIR / title, data)
    duplicates = summary[summary.serial.isin(TESTS[:4])].groupby("begin")
    print(duplicates[["trades", "equity_series"]].nunique().to_string(), flush=True)
    dump(
        DIR / "audit.json",
        dict(
            methods=len(methods),
            cases=len(summary),
            source=digest(__file__),
            files={
                f: digest(DIR / f)
                for f in (
                    "daily.parquet",
                    "ledger.parquet",
                    "scores.csv",
                    "methods.csv",
                    "prefix.csv",
                )
            },
        ),
    )


if __name__ == "__main__":
    main()
