"""同一财报口径下的静态成员对照。历史买点依然存在成分前视，仅用作分类诊断。"""

import sys
from unittest.mock import patch

import pandas as pd

from .. import receipts, peers
from . import warmup
from ..settings import OUT, require
from .common import init, ROOT, table
from . import priority, semantic, gross, fixed, metrics, independent, gross_matched

DIR = semantic.DIR / "priority"


def evidence():
    fields = ["period", "k", "code"]
    prev = pd.read_parquet(OUT / "financial_evidence.parquet")
    new = pd.read_parquet(semantic.FILES / "receipts.parquet")
    data = (
        new[new.valid]
        .drop(columns=["id", "valid"])
        .merge(prev[fields], on=fields, validate="one_to_one")
    )
    columns = ["rid", "code", "k", "day", "period"]
    raw = pd.read_parquet(OUT / "financial_ranks.parquet", columns=columns)
    ranked = receipts.ranked(data, raw)
    table(DIR / "financial_evidence.parquet", data)
    table(DIR / "financial_ranks.parquet", ranked)
    return ranked


def build():
    raw = evidence()
    original = pd.read_parquet
    p, base = peers.load_panel()
    warmup.apply(p)

    def corrected(path, *args, **kw):
        if path == OUT / "financial_ranks.parquet":
            return raw.copy()
        return original(path, *args, **kw)

    with patch.object(pd, "read_parquet", corrected):
        z = priority.build(p, base)
    table(DIR / "edges_base.parquet", z)
    records = []
    for mode in priority.VARIANTS:
        x = priority.choose(z, mode)
        if mode == "strict":
            require(x.audited.all(), "无效财报仍在严格组")
        name = "base_" + mode + ".parquet"
        was = pd.read_parquet(priority.DIR / name)
        fields = ["k", "strength", "gain", "rising"]
        same = was[fields].merge(x[fields], on=["rid", *fields], how="inner")
        table(DIR / name, x, index=True)
        records.append(
            dict(
                mode=mode,
                before=len(was),
                after=len(x),
                dropped=len(was) - len(same),
                added=len(x) - len(same),
                verified=int(x.audited.sum()),
                overrule=int((x.clear & ~x.audited).sum()),
            )
        )
    summary = pd.DataFrame(records)
    table(DIR / "coverage.csv", summary)
    print(summary.to_string(index=False), flush=True)
    names = pd.read_csv(OUT / "concepts.csv").set_index("k").name
    src = pd.read_parquet(ROOT / "fixed/selections.parquet")
    ctrl = src[src.book.eq("base") & ~src.algo.isin(priority.VARIANTS)]
    stock = pd.read_parquet(OUT / "universe.parquet")
    peer = independent.Peer(p, base)
    groups = [ctrl]
    with patch.object(priority, "DIR", DIR):
        for mode in priority.VARIANTS:
            sub = fixed.universe(stock, peer, "base", mode)
            groups.append(sub.assign(algo=mode, book="base", concept=sub.k.map(names)))
    table(semantic.DIR / "fixed/selections.parquet", metrics.joined(groups))
    summary = pd.read_csv(ROOT / "fixed/summary.csv", float_precision="round_trip")
    table(semantic.DIR / "fixed/summary.csv", summary[summary.algo.eq("online")])
    gross.baseline()


def main():
    init()
    if sys.argv[1] == "build":
        build()
    else:
        with patch.object(priority, "DIR", DIR):
            gross_matched.main()


if __name__ == "__main__":
    from . import reviewed

    with reviewed.use():
        main()
