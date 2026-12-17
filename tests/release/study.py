"""冻结开发期代表后，用固定区间和交易假设复算。数值四舍五入仅用于展示。"""

from .simulation import HERE, MODES, inputs, read, walk, replay, metrics
from .search import shortlist, score, check
import pandas as pd

PERIODS = (20170101, 20200101, 20220101, 20240101, 20250116, 20110101)


def study():
    policies = shortlist()
    records = []
    data = [inputs(read()), inputs(read(True))]
    for start in PERIODS:
        args = data[int(start < 20170101)]
        lo = args[0].searchsorted(start)
        hi = len(args[0])
        for mode in MODES:
            for k, p in policies.items():
                nav, dd, n, w, fills, _ = walk(
                    *args, lo, hi, MODES.index(mode), p.vector(), False
                )
                records.append(
                    dict(
                        start=start,
                        mode=mode,
                        name=k,
                        n=n,
                        w=w,
                        win=w / n if n else 0,
                        gain=nav - 1,
                        dd=dd,
                        buys=fills,
                        score=score(nav, dd, n, w, hi - lo),
                    )
                )
    return pd.DataFrame(records)


def annual(d, policies):
    records = []
    for k, p in policies.items():
        mark = 1.0
        frame = replay(d, p)
        for year, g in frame.groupby(frame.index // 10000):
            records.append(dict(year=year, name=k, **metrics(g, mark)))
            mark = g.nav.iloc[-1]
    return pd.DataFrame(records)


def save(file, frame):
    check(
        HERE / file,
        frame.to_csv(index=False, lineterminator="\n", float_format="%.10f").encode(),
    )


if __name__ == "__main__":
    res = study()
    save("outcomes.csv", res)
    save("annual.csv", annual(read(), shortlist()))
    for start in [20200101, 20240101, 20250116]:
        t = res[(res.start == start) & (res["mode"] == "matched")]
        for r in t.itertuples():
            print(
                start,
                r.name,
                r.n,
                "%.2f %.2f %.2f %.3f"
                % (100 * r.win, 100 * r.gain, 100 * r.dd, r.score),
            )
