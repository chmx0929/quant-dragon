"""针对切换、双仓及原三买点所有成交，逐项复核当时的同群和财报。"""

import argparse
import pandas as pd

from threadpoolctl import threadpool_limits
from . import gross, link_check as lc, panel
from .common import init, table, dump, digest
from ..settings import require


def orders(a, label):
    q = pd.read_parquet(gross.DIR / label / "orders.parquet")
    q = q[q.entry.ne("") & q.entry.notna()].copy()
    if "k" in q:
        q = q[q.k >= 0].copy()
    q = q[["signal", "code", "k"]].drop_duplicates()
    q["t"] = q.signal.map(a.p.pos)
    q["j"] = q.code.map(a.p.col)
    require(q.notna().all().all() and (q.k < 323).all(), "成交索引不能对齐")
    return q.assign(source=label)


def gather(a, labels, out):
    t = pd.concat([orders(a, label) for label in labels], ignore_index=True)
    signals = t.drop_duplicates(lc.KEY)
    idx = signals[lc.KEY]
    x = lc.collect(idx)
    require(len(idx) == len(x), "缺少逐单同群记录")
    with threadpool_limits(1):
        ledger = lc.records(a, x)
    z = signals.merge(ledger, on=[*lc.KEY, "signal", "code"], validate="one_to_one")
    require(
        len(z) == len(signals) and z.last_input.lt(z.signal).all(), "收盘之前信息不一致"
    )
    require((z.peer_count.ge(1) & z.age.between(1, 120)).all(), "同伴关系不存在")
    require(
        not a.risk.all[z.t, z.j].any() and not a.risk.morning[z.t + 1, z.j].any(),
        "风险股出现",
    )
    require(
        (z.verified | z.clear).all()
        and z.loc[z.override, "rho2"].ge(0.35 - 1e-10).all(),
        "同群不符合准入",
    )
    require(not ((z.code == z.peer1) | (z.code == z.peer2)).any(), "同群自证")
    table(out / "ledger.csv", ledger)
    table(out / "labels.parquet", t)
    dump(
        out / "profiles.json",
        dict(
            signals=len(z),
            direct=int(z.verified.sum()),
            override=int(z.override.sum()),
            labels=labels,
            ledger=digest(out / "ledger.csv"),
        ),
    )
    print(
        "all",
        len(z),
        "direct",
        int(z.verified.sum()),
        "override",
        int(z.override.sum()),
        flush=True,
    )


def main():
    options = argparse.ArgumentParser()
    options.add_argument("--out", default="issuer_review")
    options.add_argument("--labels", nargs="+", default=["seam"])
    args = options.parse_args()
    init()
    a = panel.assets()
    gather(a, args.labels, gross.DIR / args.out)


if __name__ == "__main__":
    main()
