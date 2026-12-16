"""在相隔不等的历史截面物理删去后续数据和未来上市证券，再复建波段。"""

from types import SimpleNamespace
import pandas as pd
import numpy as np
from engine import v7_peer
from ..settings import START, END, require
from ..peers import load_panel
from .common import init, table
from .independent import AUD


def clipped(p, day):
    stop = p.pos[day] + 1
    idx = np.array(
        [j for j, c in enumerate(p.codes) if p.master["stocks"][c][1] <= day]
    )
    q = SimpleNamespace(codes=[p.codes[j] for j in idx], days=p.days[:stop])
    q.pos = dict(zip(q.days, range(len(q.days)), strict=True))
    q.col = dict(zip(q.codes, range(len(q.codes)), strict=True))
    for k in ["suitable", "delisted", "amount", "bounded"]:
        setattr(q, k, np.ascontiguousarray(getattr(p, k)[:stop, idx]))
    close = p.close[:stop, idx]
    q.available = q.suitable & np.isfinite(close)
    q.mark = pd.DataFrame(close * p.factor[:stop, idx]).ffill().to_numpy()
    q.ret = np.full_like(q.mark, np.nan)
    q.ret[1:] = q.mark[1:] / q.mark[:-1] - 1
    q.ret[q.delisted] = -1
    use = np.zeros_like(q.suitable)
    use[1:] = q.suitable[:-1] & np.isfinite(q.mark[:-1]) & np.isfinite(q.ret[1:])
    q.market = (
        1 + np.where(use, q.ret, 0.0).sum(axis=1) / np.maximum(1, use.sum(axis=1))
    ).cumprod()
    require(
        np.allclose(q.market, p.market[:stop], atol=1e-11, rtol=0),
        "剔除未来列使市场变化",
    )
    return q


def compare(p, reference, day, transactions):
    q = clipped(p, day)
    rebuilt = v7_peer.Book(q)
    expected = [w for w in reference.waves if w.confirmed < len(q.days)]
    require(len(expected) == len(rebuilt.waves), "截断后波段数量改变")
    max_gap = 0.0
    roles = 0
    for u, v in zip(expected, rebuilt.waves, strict=True):
        x, y = reference.freeze(u), rebuilt.freeze(v)
        max_gap = max(max_gap, abs(x.pop("move") - y.pop("move")))
        require(
            x == y and list(x["members"]) == list(y["members"]),
            "截断后波段或角色改变 " + day,
        )
        roles += len(x["members"])
    require(max_gap < 1e-10, "联动组收益不一致")
    links = 0
    for row in transactions[transactions.signal <= day].itertuples():
        x = reference.link(row.signal, row.code)
        y = rebuilt.link(row.signal, row.code)
        a = reference.measure(row.signal, row.code, x)
        b = rebuilt.measure(row.signal, row.code, y)
        require(
            a == b
            and (
                (x is None and y is None)
                or (x is not None and y is not None and x["wave"] == y["wave"])
            ),
            "截断后角色强度不符",
        )
        links += 1
    return dict(
        day=day,
        listed=len(q.codes),
        later=len(p.codes) - len(q.codes),
        waves=len(expected),
        roles=roles,
        signals=links,
        move_error=max_gap,
    )


def main():
    init()
    p, w = load_panel()
    base = v7_peer.Book(p, w)
    sales = pd.read_csv(AUD / "orders.csv", dtype={"signal": str})
    results = []
    for stop in [
        START,
        "20220331",
        "20221230",
        "20231229",
        "20240930",
        "20241231",
        "20250630",
        "20251231",
        "20260630",
        "20260930",
        END,
    ]:
        day = max(a for a in p.days if a <= stop)
        row = compare(p, base, day, sales)
        results.append(row)
        print(row, flush=True)
        table(AUD / "prefix.csv", pd.DataFrame(results))


if __name__ == "__main__":
    main()
