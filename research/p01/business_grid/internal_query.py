"""还原内置阈值网格的任意编号，含财报和同群证据。"""

import argparse

import pandas as pd

from . import audit, events, evidence_audit, halt, interior, replay
from .attribution import CORE
from .settings import check, require


def detail(x, b, s, folder, parts):
    h, o = interior.trace(x, b, interior.encoded(s[None, :])[0], parts)
    stat = audit.summary(h, o)
    perf = audit.slices(h, o).reset_index()
    replay.persist(folder, "nav", h)
    replay.persist(folder, "trades", o)
    replay.persist(folder, "periods", perf)
    if len(o) and x.mode != "online":
        for field in ("purchase", "sale"):
            if field not in o:
                o[field] = float("nan")
        proof = evidence_audit.proof_sheet(x.a.p, x.mode, orders=o)
        replay.persist(folder, "evidence", proof)
    replay.persist(
        folder,
        "account",
        pd.DataFrame(
            [
                {
                    **stat,
                    **halt.stopped(h, o),
                    **dict(zip(interior.BUY_FIELDS, b, strict=True)),
                    **dict(zip(interior.SELL_FIELDS, s, strict=True)),
                }
            ]
        ),
    )
    return stat


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("mode", choices=CORE)
    cli.add_argument("buy_id", type=int)
    cli.add_argument("sell_id", type=int)
    args = cli.parse_args()
    check()
    b = pd.read_parquet(interior.ROOT / "buy.parquet").to_numpy()
    s = pd.read_parquet(interior.ROOT / "sell.parquet").to_numpy()
    require(0 <= args.buy_id < len(b) and 0 <= args.sell_id < len(s), "坐标越界")
    a = events.assets()
    events.with_book(a, "base")
    x = events.tape(a, args.mode)
    folder = interior.ROOT / "lookup" / f"{args.mode}_{args.buy_id}_{args.sell_id}"
    result = detail(x, b[args.buy_id], s[args.sell_id], folder, interior.masks(x))
    print(folder, result)


if __name__ == "__main__":
    main()
