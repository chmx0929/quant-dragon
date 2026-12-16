"""封存分支证据限制的独立候选，在接续记录中重建各次收盘的选择。"""

import argparse
from datetime import datetime
import json
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd

from . import decision_extension as de, nested, witness_history as wh
from .common import init, digest, dump
from ..settings import require

DIR = wh.DIR / "extension"
LOCK = DIR / "locked.json"
HIST = wh.destination("base")
DAILY = wh.DIR / "audit/base"
STOCK = de.stock


def plan():
    methods = (
        pd.read_csv(nested.read(HIST, "methods.csv"))
        .set_index("algo")
        .loc[list(wh.WATCH)]
    )
    sides = pd.read_csv(nested.read(HIST, "sides.csv"))
    require(
        sides.branch.isin([0, 1, 2, 3]).all()
        and sides.market.eq(33).all()
        and methods.state.isin([1, 2, 18]).all()
        and sides.layer.isin([0, 1]).all(),
        "登记范围外的规则",
    )
    for leg, key in (("yes", "first"), ("no", "second")):
        idx = methods[leg].to_numpy()
        require(
            np.array_equal(sides.layer.to_numpy()[idx], methods[key].to_numpy())
            and (sides.branch.to_numpy()[idx] < 2).all() == (leg == "yes")
            and (sides.branch.to_numpy()[idx] >= 2).all() == (leg == "no"),
            "分支证据或类型不符",
        )
    return methods, sides


def freeze():
    de.freeze()
    deps = [
        "witness_extension.py",
        "WITNESS_EXTENSION.md",
        "branch_evidence.py",
        "witness_history.py",
        "BRANCH_EVIDENCE.md",
    ]
    files = {k: digest(Path(__file__).parent / k) for k in deps}
    files["parent"] = digest(de.LOCK)
    for label, root, names in [
        ("history", HIST, ["methods.csv", "sides.csv", "recent_2.npz"]),
        ("account", DAILY, ["daily.parquet", "all.parquet"]),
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
        require(old == saved, "分支证据的封存发生变化")
    else:
        dump(LOCK, dict(timestamp=datetime.now(de.cb.TZ).isoformat(), **saved))
    print("locked", digest(LOCK), flush=True)


def method(a, frame, sides):
    base = STOCK(a, frame, sides)
    ok = frame.ranked.eq(1) | frame.sources.ge(1)
    require(
        np.array_equal(frame.ranked.eq(1), frame.proof.mod(4).ge(2))
        and (frame.sources <= frame.supports).all(),
        "财报同伴不匹配",
    )
    stricter = STOCK(a, frame.loc[ok], sides)
    return np.where(sides.layer.to_numpy()[:, None] == 1, stricter, base)


def run(last, dry=False):
    if not dry:
        freeze()
    require(not dry or last == "20261215", "追加日需先封存")
    with (
        patch.object(de, "DIR", DIR),
        patch.object(de, "HIST", HIST),
        patch.object(de, "DAILY", DAILY),
        patch.object(de, "NAMES", wh.WATCH),
        patch.object(de, "LOCK", LOCK),
        patch.object(de, "research_plan", plan),
        patch.object(de, "stock", method),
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
