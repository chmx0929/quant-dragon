"""任意大网格坐标的逐笔、逐日、风控、同群与财报举证。"""

import argparse
import json

import numpy as np
import pandas as pd

from . import (
    audit,
    design,
    events,
    evidence_audit,
    halt,
    inside,
    kernel,
    peers,
    summarize,
)
from .settings import OUT, check, require


def persist(root, name, frame):
    root.mkdir(exist_ok=True, parents=True)
    frame.to_csv(root / (name + ".csv"), index=False, encoding="utf-8-sig")


def detail(x, b, s):
    h, o = audit.trace(x, b, s)
    data, nav = summarize.evaluate(x, np.asarray([b]), np.asarray([s]), daily=True)
    audit.verify_summary(data[0], h, o)
    require(np.allclose(nav[0], h.nav, atol=1e-9, rtol=0), "逐日净值检验失败")
    stop = halt.stopped(h, o)
    if x.mode == "online" or o.empty:
        proof = pd.DataFrame()
    else:
        source = inside.PARENTS.get(x.mode, x.mode)
        for key in ("purchase", "sale"):
            if key not in o:
                o[key] = np.nan
        proof = evidence_audit.proof_sheet(x.a.p, source, x.a.book, orders=o)
        require(len(proof) == len(o), "订单证据缺失")
        if x.mode in inside.PARENTS:
            folder = inside.DEST / f"{x.a.book}_{source}"
            members = pd.read_parquet(folder / "members.parquet")
            account = x.df.reset_index()[["day", "code", "rid"]]
            valid = (
                o[["signal", "code"]]
                .rename(columns={"signal": "day"})
                .merge(account, on=["day", "code"], how="left", validate="one_to_one")
            )
            witness = members.groupby("rid").code.agg("、".join)
            proof["实际交集观察名单"] = valid.rid.map(witness).to_numpy()
            require(proof["实际交集观察名单"].notna().all(), "交集证据缺失")
    return data[0], h, o, proof, stop


def bundle(root, x, b, s):
    data, h, o, proof, stop = detail(x, b, s)
    persist(root, "nav", h)
    persist(root, "trades", o)
    persist(root, "periods", audit.slices(h, o).reset_index())
    if len(proof):
        persist(root, "evidence", proof)
    keep = pd.DataFrame(
        [
            dict(
                mode=x.mode,
                book=x.a.book,
                **dict(zip(design.BUY_COLS, b, strict=True)),
                **dict(zip(design.SELL_COLS, s, strict=True)),
                **dict(zip(kernel.FIELDS, data, strict=True)),
                **stop,
            )
        ]
    )
    persist(root, "account", keep)
    return data, h, o, stop


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("mode", choices=halt.ACTIVE)
    cli.add_argument("stock_id", type=int)
    cli.add_argument("buy_id", type=int)
    cli.add_argument("sell_id", type=int)
    cli.add_argument("--book", choices=peers.BOOKS, default="base")
    opt = cli.parse_args()
    check()
    ids = {k: getattr(opt, k) for k in summarize.DIMS}
    b, s = summarize.parameters(pd.DataFrame([ids]), *design.grid("strategy"))
    a = events.assets()
    events.with_book(a, opt.book)
    x = inside.tape(a, opt.mode, stock=True)
    dest = (
        OUT
        / "lookup"
        / f"{opt.book}_{opt.mode}_{opt.stock_id}_{opt.buy_id}_{opt.sell_id}"
    )
    data, h, o, stop = bundle(dest, x, b[0], s[0])
    print(
        json.dumps(
            {
                "path": str(dest),
                **ids,
                **dict(zip(kernel.FIELDS, data.tolist(), strict=True)),
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
