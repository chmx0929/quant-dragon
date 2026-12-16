"""独立复权快照重建。供应商后续修订不回填原始回放，检验其间接影响。"""

from unittest.mock import patch
import argparse
import json
import numpy as np
import pandas as pd
from online.p01 import roles_data as rd
from research.p01.verify_online import PRICE
from . import (
    forward_panel as fp,
    forward_choices as fc,
    gross,
    reviewed,
    strict,
    spot,
    reference,
    manual,
)
from .common import init, dump, table, digest
from ..settings import require, OUT


def restore():
    a = strict.ORIGINAL()
    p = a.p
    a.dest = strict.ROOT / "factor_check"
    a.dest.mkdir(parents=True, exist_ok=True)
    a.cut = a.stop - 1
    a.prices = np.load(OUT / "concept_close.npy")
    with patch.object(gross, "DIR", reviewed.DEST):
        q = spot.load("adj_factor")["adj_factor"]
    ref = p.factor[: len(q)]
    mask = np.isfinite(p.close[: len(q)])
    mask[: a.begin] = False
    require(np.isfinite(q[mask]).all() and (q[mask] > 0).all(), "替代复权数据不足")
    t, j = np.where(mask & (q != ref))
    changes = pd.DataFrame(
        dict(
            day=np.array(p.days)[t],
            code=np.array(p.codes)[j],
            before=ref[t, j],
            now=q[t, j],
        )
    )
    table(a.dest / "changes.csv", changes)
    first = int(t.min()) if len(t) else a.cut
    ref[mask] = q[mask]
    rd.reprice(p)
    p.aopen = p.open * p.factor
    waves = fp.detect(p, a.dest)
    orig = a.waves
    a.waves = waves

    def groups(ws):
        return [
            (w.wave, w.confirmed, w.start, w.members, w.masks)
            for w in ws
            if w.confirmed <= a.cut
        ]

    same = groups(waves) == groups(orig)
    print(
        "differences",
        len(t),
        "code",
        changes.code.nunique(),
        "wave identity",
        same,
        flush=True,
    )
    meta = dict(
        priced=int(mask.sum()),
        different=len(t),
        codes=int(changes.code.nunique()),
        wave_identity=same,
        waves=len(groups(waves)),
        start=p.days[first],
        end=p.days[a.cut],
        days=a.stop - first,
    )
    dump(a.dest / "variants.json", meta)
    return a, first, meta


def rebuild(a, first):
    strict.apply(a, False)
    frame = fc.join(a, first, price=PRICE, features=OUT)
    fc.select(a, first, frame)
    return pd.read_csv(a.dest / "seam_choices.csv").checked.sum()


def match(a, first):
    strict.apply(a, False)
    fc.online(a, first, features=OUT)
    ac = manual.Account(a)
    rule = reference.set_control(ac)
    control = pd.read_csv(
        strict.ROOT / "fixed/controls.csv", float_precision="round_trip"
    )
    orders = pd.read_parquet(strict.ROOT / "fixed/orders.parquet")
    for row in control[control.algo == "online"].itertuples():
        start = int(a.market.t[a.market.day.ge(str(row.begin) + "0101")].iloc[0])
        start = max(a.begin, start - 1)
        d, o = gross.exact(ac, rule, begin=start, keep_misses=True)
        ref = orders[(orders.algo == row.algo) & (orders.begin == row.begin)]
        keys = ["code", "signal", "entry", "exit_signal", "exit"]
        require(
            np.array_equal(o[keys].to_numpy(), ref[keys].to_numpy()),
            "线上买卖点发生变化",
        )
        for k, value in gross.measure(d, o).items():
            require(abs(getattr(row, k) - value) < 1.0e-10, "对照指标变化 " + k)
    return len(control[control.algo == "online"])


def body(a):
    # 入场首选与波段编号相同，比较所有交易和候选所依赖的复权价格。
    changes = pd.read_csv(a.dest / "changes.csv")
    records = []
    for group in ("focus", "handoff", "fixed"):
        q = pd.read_parquet(strict.ROOT / group / "orders.parquet")
        z = q[q.entry.ne("") & q.code.isin(changes.code)]
        require(z.empty, "涉及被修订证券，需补充逐笔复查 " + group)
        records.append(dict(group=group, orders=len(q), affected=len(z)))
    table(a.dest / "orders.csv", pd.DataFrame(records))
    return records


def main():
    c = argparse.ArgumentParser()
    c.add_argument(
        "--only", choices=["choices", "online", "finish", "all"], default="all"
    )
    args = c.parse_args()
    init()
    a, first, meta = restore()
    if args.only in ("choices", "all"):
        count = rebuild(a, first)
        dump(
            a.dest / "choices.json",
            dict(count=int(count), sha=digest(a.dest / "seam_choices.csv")),
        )
    if args.only in ("online", "all"):
        if args.only == "all":
            a, first, meta = restore()
        count = match(a, first)
        dump(
            a.dest / "online.json",
            dict(controls=count, sha=digest(a.dest / "online.csv")),
        )
    if args.only in ("finish", "all"):
        require(meta["wave_identity"], "价格联动群存在差异，另行复查")
        check = body(a)
        for name in ("choices", "online"):
            meta[name] = json.loads((a.dest / (name + ".json")).read_bytes())
        dump(a.dest / "verified.json", meta | dict(orders=check))
        print(meta, flush=True)


if __name__ == "__main__":
    main()
