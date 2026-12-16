"""为全部分支信号计算同时可用的概念。早期名单与发行条件后续再与现时点交叉。"""

from contextlib import contextmanager
import argparse
from unittest.mock import patch
import sys

import numpy as np
import pandas as pd

from . import (
    alignment as al,
    decision_set as ds,
    nested,
    specificity as sp,
    universal_links as ul,
)
from .common import digest, dump, init, table
from ..settings import require

DIR = ds.DIR / "labels"


@contextmanager
def separate():
    with (
        patch.object(ul, "root", lambda: DIR),
        patch.object(al, "folder", lambda: DIR),
        patch.object(sp, "DIR", DIR / "specific"),
    ):
        yield


def build():
    source = ds.ft.DIR / "recent"
    x = pd.read_parquet(nested.read(source, "features.parquet"))
    p = x.price
    r = x.r1
    a = (
        (r > 0)
        & (x.body >= 0)
        & (x.location > 0.55)
        & (x.amount >= 0.7)
        & (x.mv <= 800)
        & (p > 2)
        & x.weak.eq(0)
    )
    b = (r > 3.5) & (r < 9.8) & (p >= 3) & (x.amount >= 1)
    selected = a | b
    with np.load(nested.read(ds.rb.DIR / "recent", "eligibility.npz")) as f:
        require(not (f["eligible"] & ~selected.to_numpy()).any(), "预筛漏选原始对象")
    q = x[selected].copy()
    q["key"] = q.index
    rename = {
        "theme": "k",
        "theme_n": "same",
        "corr_best": "rho1",
        "corr_second": "rho2",
        "companions": "same_ret",
        "participation": "same_up",
        "agreed": "agree",
    }
    columns = [
        "t",
        "j",
        "age",
        "wave",
        "key",
        *rename,
        "proof",
        "clear",
        "own60",
        "own20",
        "supports",
        "sources",
        "ranked",
        "viafit",
    ]
    slim = q[columns].rename(columns=rename).reset_index(drop=True)
    require(
        len(slim) == len(q)
        and slim.k.ge(0).all()
        and not slim.duplicated(["t", "j"]).any(),
        "潜在概念行重复",
    )
    table(DIR / "potential.parquet", slim)
    dump(
        DIR / "subset.json",
        dict(
            n=len(q),
            source=digest(source / "audit.json"),
            sha=digest(DIR / "potential.parquet"),
        ),
    )
    print(len(q), int(a.sum()), int(b.sum()), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "task", choices=["build", "links", "specific", "confidence", "all"]
    )
    args = parser.parse_args()
    init()
    with separate():
        if args.task in ("build", "all"):
            build()
        if args.task in ("links", "all"):
            with patch.object(sys, "argv", ["universal_links", "links"]):
                ul.main()
        if args.task in ("specific", "all"):
            sp.main()
        if args.task in ("confidence", "all"):
            with patch.object(
                sys,
                "argv",
                ["universal_links", "flows", "answers", "external", "assemble"],
            ):
                ul.main()


if __name__ == "__main__":
    main()
