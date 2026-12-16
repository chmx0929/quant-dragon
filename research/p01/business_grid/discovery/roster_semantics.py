"""按名次换仓的研究案例。手工核对只用于呈现证据，不准作为模型输入。"""

import argparse
from pathlib import Path
import pandas as pd

from . import casebook, roster_audit, enriched
from .common import init, table, dump, digest
from ..settings import require


def review(key):
    root = roster_audit.outpath(key)
    sources = sorted(
        f
        for f in Path(__file__).parent.glob("reviewed_*.csv")
        if f.name != casebook.NOTES.name
    )
    x = casebook.independent(root, sources)
    o = pd.read_parquet(root / "orders.parquet")
    o = o[o.entry.ne("")].copy()
    fields = [
        "signal",
        "code",
        "k",
        "concept",
        "relation",
        "note",
        "manual_url",
        "reply",
        "pin",
        "answer_id",
        "actual_date",
    ]
    ledger = o.merge(x[fields], how="left", on=fields[:4], validate="many_to_one")
    require(ledger.relation.notna().all() and len(ledger) == len(o), "成交未能匹配说明")
    stats = ledger.groupby(["algo", "begin", "relation"], as_index=False).agg(
        trades=("entry", "size")
    )
    table(root / "evidence.csv", x)
    table(root / "groups.csv", stats)
    table(root / "annotated.parquet", ledger)
    info = dict(
        files={f.name: digest(f) for f in [casebook.NOTES, *sources]},
        items=len(x),
        groups=x.relation.value_counts().to_dict(),
        answers=int(x.answer_time.ne("").sum()),
        sha=digest(root / "evidence.csv"),
    )
    dump(root / "review.json", info)
    print(key, info["groups"], flush=True)


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("keys", nargs="+")
    opts = cli.parse_args()
    init()
    for key in opts.keys:
        require(
            key in ("base", "expanded")
            or key
            in [
                f"{p}/{j}"
                for p in ("partial", "verified")
                for j in range(1, len(enriched.CASES))
            ],
            "未知策略目录",
        )
        review(key)


if __name__ == "__main__":
    main()
