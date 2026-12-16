"""已见数据到 12 月 4 日为止。参照价格参数接续验证。"""

import argparse
from datetime import datetime
import json
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd

from . import (
    anchor_accounts as ao,
    decision_extension as de,
    nested,
    witness_extension as we,
)
from .common import init, digest, dump
from ..settings import require

DIR = ao.DIR / "extension"
LOCK = DIR / "locked.json"
HIST = ao.destination("base")
DAILY = ao.DIR / "audit/base"
TARGETS = (
    21337,
    21336,
    21338,
    21330,
    21774,
    21780,
    21781,
    21782,
    1363,
    1364,
    3144,
    8906,
)
WATCH = tuple("A" + str(k) for k in TARGETS)


def plan():
    methods = (
        pd.read_csv(nested.read(HIST, "methods.csv")).set_index("algo").loc[list(WATCH)]
    )
    ids = np.unique(methods[["yes", "no"]])
    sides = pd.read_csv(nested.read(HIST, "sides.csv")).loc[ids].copy()
    menu = pd.read_csv(nested.read(HIST, "anchors.csv")).set_index("variant")
    for col in ["low", "high", "depth", "method"]:
        sides[col] = sides.variant.map(menu[col]).fillna(
            "volume" if col == "method" else (0 if col == "depth" else 10)
        )
    base = sides.loc[methods.yes]
    second = sides.loc[methods.no]
    require(
        np.array_equal(base.variant, TARGETS)
        and base.method.eq("majority").all()
        and base.layer.eq(1).all()
        and second.layer.eq(0).all()
        and second.branch.eq(2).all()
        and second.line.eq(5).all()
        and base.branch.eq(1).all()
        and methods.state.eq(2).all(),
        "主段参数定义有异",
    )
    return methods, sides


def freeze():
    we.freeze()
    deps = [
        "anchor_extension.py",
        "ANCHOR_EXTENSION.md",
        "anchor_accounts.py",
        "anchor_train.py",
        "witness_anchors.py",
        "WITNESS_ANCHORS.md",
        "witness_windows.py",
        "witness_fringe.py",
        "witness_axes.py",
        "witness_joint.py",
    ]
    files = {k: digest(Path(__file__).parent / k) for k in deps}
    files["parent"] = digest(we.LOCK)
    for label, root, names in [
        ("history", HIST, ["methods.csv", "sides.csv", "anchors.csv", "recent_2.npz"]),
        ("account", DAILY, ["daily.parquet", "all.parquet"]),
        (
            "training",
            ao.at.DIR / "base",
            ["ranking.csv", "past.parquet", "formation.parquet"],
        ),
    ]:
        for name in names:
            files[label + "/" + name] = digest(nested.read(root, name))
    methods, sides = plan()
    saved = dict(
        asof=de.fs.LAST,
        methods=methods.T.to_dict("list"),
        sides=sides.to_dict("list"),
        files=files,
    )
    if LOCK.exists():
        old = json.loads(LOCK.read_bytes())
        old.pop("timestamp")
        require(old == saved, "反弹深度封存发生变化")
    else:
        dump(LOCK, dict(timestamp=datetime.now(de.cb.TZ).isoformat(), **saved))
    print("locked", digest(LOCK), flush=True)


def stock(a, frame, sides):
    # 独立算昨日收盘与各锚点的收益。此处不能读取次日开盘、卖出或收益标签。
    x = de.panel.aligned(a, frame, "priority").copy()
    x["agreed"] = frame.loc[x.index, "agree"].to_numpy()
    x["intra"] = x.t.to_numpy() - a.begin
    dates = a.p.days[a.begin : a.stop]
    z = de.SimpleNamespace(points=x, days=dates)
    t = x.t.to_numpy(int)
    j = x.j.to_numpy(int)
    valid, ranks = de.rb.stocks(z)
    supports = (
        frame.loc[x.index, "sources"].ge(1).to_numpy() | x.verified.eq(1).to_numpy()
    )
    rows = valid[1] & supports
    require(
        (t >= 20).all() and (np.diff(t * len(a.p.codes) + j) > 0).all(),
        "参照日重叠或不足",
    )
    output = np.full((len(sides), len(dates)), -1, np.int16)
    negative = sides.branch.eq(2).to_numpy()
    output[negative] = we.STOCK(a, frame, sides[negative])
    px = a.p.adj
    values = {}
    with np.errstate(invalid="ignore", divide="ignore"):
        for w in range(5, 21):
            values[w] = de.factors.ratio(px[t - 1, j], px[t - w, j]).astype(np.float32)
    gate = de.ds.li.markets(a.market)[1]
    for pos, leg in enumerate(sides.itertuples()):
        if leg.branch != 1:
            continue
        cols = list(range(int(leg.low), int(leg.high) + 1))
        passing = np.zeros(len(rows), np.int16)
        for w in cols:
            passing += values[w] < leg.depth
        accepted = rows & (passing > len(cols) // 2)
        ids = de.rb.choices(
            z,
            np.ones(len(rows), np.int32),
            ranks[1],
            accepted,
            pd.DataFrame([{"mask": 1, "need": 1}]),
        )[0]
        output[pos] = np.where((ids >= 0) & gate[leg.market], j[ids], -1)
    return output


def run(last, dry):
    if not dry:
        freeze()
    require(not dry or last == "20261215", "追加日需预先封存")
    with (
        patch.object(de, "DIR", DIR),
        patch.object(de, "HIST", HIST),
        patch.object(de, "DAILY", DAILY),
        patch.object(de, "NAMES", WATCH),
        patch.object(de, "LOCK", LOCK),
        patch.object(de, "research_plan", plan),
        patch.object(de, "stock", stock),
        patch.object(de, "freeze", lambda: None),
    ):
        de.run(last, dry)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--last", choices=["20261215", "20261216"])
    parser.add_argument("--dry", action="store_true")
    args = parser.parse_args()
    init()
    if args.last:
        run(args.last, args.dry)
    else:
        freeze()


if __name__ == "__main__":
    main()
