"""用信号日同群涨幅替代 P01 原概念门的成交、持仓和排序对照。"""

from __future__ import annotations

from copy import copy
import argparse
import numpy as np
import pandas as pd

from research.concept_roles.rotation.common import (
    COST,
    START,
    END,
    POOLS,
    panel,
    window,
    read,
    save,
    digest,
)
from datahub import minute_io
from . import (
    allocation,
    execution,
    group,
    portfolio,
    reconstruct,
    replace_sector,
    study,
)
from .execution import BARS

FOLDER = replace_sector.FOLDER / "followup"


def extra():
    rows = read(replace_sector.FOLDER / f"no_concept_{END}.json")["rows"]
    return sorted(
        {r["code"] for r in rows if r["pct"] > 5.0} - set(execution.symbols())
    )


def collect():
    FOLDER.mkdir(exist_ok=True, parents=True)
    codes = extra()
    with np.load(execution.FOLDER / "bars.npz", allow_pickle=False) as f:
        days = f["days"].tolist()
    raw = np.full((len(codes), len(days), len(BARS)), np.nan)
    inputs = {}
    for i, c in enumerate(codes):
        path = minute_io.MIN_DIR / (c.replace(".", "_") + ".parquet")
        q = execution.extract(c, days)
        inputs[c] = digest(path) if path.exists() else None
        if q is not None:
            raw[i] = q
        if i % 100 == 0:
            print(i, len(codes), flush=True)
    dest = FOLDER / "extra.npz"
    np.savez_compressed(dest, raw=raw, codes=codes, days=days)
    save(
        FOLDER / "extra.json",
        dict(sha256=digest(dest), inputs=inputs, days=len(days), columns=BARS),
    )
    print("额外分钟", len(codes), sum(v is None for v in inputs.values()), flush=True)


def decode(p):
    codes, raw = execution.decode(p)
    path = FOLDER / "extra.npz"
    meta = read(FOLDER / "extra.json")
    if meta["sha256"] != digest(path) or tuple(meta["columns"]) != BARS:
        raise ValueError("未核实的分钟价格")
    with np.load(path, allow_pickle=False) as f:
        if list(f["codes"]) != extra() or list(f["days"]) != list(
            p.days[p.days >= START]
        ):
            raise ValueError("分钟代码或日历不同")
        codes = np.r_[codes, np.array([p.col[k] for k in f["codes"]])]
        raw = np.concatenate([raw, np.rint(f["raw"] * 100) / 100.0], axis=0)
    return codes, raw


def trader(x, z):
    """沿用逐日行业排序。当日非本股同伴成交收益均值达到 1% 才入列。"""
    y = copy(x)
    y.cue = np.zeros((len(x.ids), 1, 20), np.int32)
    y.cause = np.zeros_like(y.cue)
    for key, n in (("original", 0), ("weak", 19)):
        y.cue[:, 0, n] = x.dates[key][0]
        y.cause[:, 0, n] = x.dates[key][1]
    y.current = z.current.to_numpy()
    return y


def choices(y, key, floor=0.01):
    return [
        [(i, j) for i, j in day if y.current[i] >= floor]
        for day in allocation.lists(y, key)
    ]


def verify(x, z, key, orders):
    low, high, gap, sell = allocation.STRATEGIES[key]
    label = "weak" if sell == 19 else "original"
    plan = next(
        arr
        for d, arr in reconstruct.plans(x, z, False)
        if d["gate"] == "strong"
        and d["low"] == low
        and d["high"] == high
        and d["gap"] == gap
    )
    chosen = np.array([row[0][0] if row else -1 for row in orders])
    if not np.array_equal(plan, chosen):
        raise ValueError("替换概念后的首选股不一致")
    return reconstruct.account(x, plan, label, gap)


def run():
    study.check_lock()
    p = panel(END)
    codes, raw = decode(p)
    a = portfolio.make_inputs(p, END)
    results = []
    slices = []
    for src in POOLS:
        x, z = reconstruct.inputs(p, a, group.registry(p, src), False)
        y = trader(x, z)
        book = {k: choices(y, k) for k in ("linked", "entry", "strict", "loose")}
        for clock in ["open", *BARS[1:-1]]:
            e = copy(y)
            e.p = copy(p)
            if clock != "open":
                e.p.open = execution.quote(p, codes, raw, clock)
                e.items = (execution.opened(p, a.q, e.p.open),)
            for key, offers in book.items():
                for slots, scale in [(1, 1.0), (1, 0.6), (2, 1.0), (3, 1.0)]:
                    label = f"{key}-{src}-{slots}-{round(scale * 100)}-{clock}"
                    for cost in [COST, COST + 0.003]:
                        q = allocation.run(
                            e, key, offers, slots, scale, *window(p), cost=cost
                        )
                        stats = q.metrics(label, cost=cost)
                        if clock == "open" and cost == COST:
                            if slots == 1 and scale == 1:
                                old = verify(x, z, key, offers)
                                if not np.allclose(
                                    q.nav.nav, old.nav.nav, rtol=0, atol=1e-10
                                ):
                                    raise ValueError("两套账户净值不同")
                                fields = [
                                    "code",
                                    "signal",
                                    "entry",
                                    "exit_signal",
                                    "exit",
                                ]
                                pd.testing.assert_frame_equal(
                                    q.orders[fields], old.orders[fields]
                                )
                                q = old
                            q.save(FOLDER / label)
                            slices.extend(q.sliced(label))
                            slices.extend(
                                allocation.windows(
                                    FOLDER, label, e, key, offers, slots, scale
                                )
                            )
                        if clock == "open" and cost > COST:
                            slices.append(dict(slice="double", **stats))
                        if (
                            clock != "open"
                            and cost == COST
                            and key == "linked"
                            and slots in (1, 3)
                            and scale == 1
                        ):
                            q.save(FOLDER / label)
                        results.append(
                            dict(
                                source=src,
                                method=key,
                                slots=slots,
                                scale=scale,
                                minute=clock,
                                **stats,
                            )
                        )
            del e
            print(src, clock, len(results), flush=True)
    pd.DataFrame(results).to_csv(
        FOLDER / "minutes.csv", index=False, encoding="utf-8-sig"
    )
    pd.DataFrame(slices).to_csv(
        FOLDER / "slices.csv", index=False, encoding="utf-8-sig"
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action", choices=("collect", "run"))
    opts = cli.parse_args()
    (collect if opts.action == "collect" else run)()
