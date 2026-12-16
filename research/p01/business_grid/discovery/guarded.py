"""保留原实验，从原文计算附加排除后在新目录复用三层策略网格。"""

from contextlib import contextmanager
import json
import sys
from unittest.mock import patch
import numpy as np
import pandas as pd

from . import (
    blend_grid as bg,
    enriched,
    event_checks as ec,
    gross,
    strict,
    strict_cross as sc,
)
from .common import init, table, dump, digest
from ..settings import require

PARENT = strict.ROOT
DIR = PARENT / "guarded"
CASE = 2
BASE_APPLY = strict.apply


def prepare():
    init()
    a = bg.sources("lagged")
    dest = DIR / "additional.npz"
    x0 = []
    for label, (x, y) in enriched.exclusions(a, "verified"):
        x0.append(
            dict(
                case=label,
                close=int((x & ~a.risk.all).sum()),
                open=int((y & ~a.risk.morning).sum()),
            )
        )
        if label == enriched.CASES[CASE]:
            DIR.mkdir(exist_ok=True, parents=True)
            np.savez_compressed(dest, days=a.p.days, codes=a.p.codes, close=x, before=y)
            require(
                y[a.p.pos["20261130"], a.p.col["001389.SZ"]],
                "11月28日条件成就公告未进入早间核验",
            )
    table(DIR / "groups.csv", pd.DataFrame(x0))
    paths = [
        ec.DIR / "verified_vesting.csv",
        ec.DIR / "cases_verified/cases.json",
        PARENT / "constraints/recent/mask.npz",
    ]
    dump(
        DIR / "additional.json",
        dict(
            hash=digest(dest),
            case=enriched.CASES[CASE],
            evidence={str(f.relative_to(PARENT)): digest(f) for f in paths},
        ),
    )
    del a
    with active():
        strict.base()
        controls = pd.read_csv(DIR / "fixed/controls.csv")
        old = pd.read_csv(ec.DIR / "review_verified_cases/accounts.csv")
        cmp = old[(old.case == enriched.CASES[CASE]) & old.algo.eq("线上")]
        comp = controls.merge(cmp, on="begin", validate="one_to_one")
        require(
            len(comp) == 5
            and all(
                np.allclose(comp[c + "_x"], comp[c + "_y"], rtol=1.0e-10, atol=1.0e-10)
                for c in gross.METRICS
            ),
            "基准口径不符",
        )
        sc.prepare()


def load():
    state = json.loads((DIR / "additional.json").read_bytes())
    f = DIR / "additional.npz"
    require(
        state["hash"] == digest(f)
        and all(digest(PARENT / k) == v for k, v in state["evidence"].items()),
        "附加风控数据变化",
    )
    with np.load(f) as src:
        return dict(src)


def amended(a, early):
    require(not early, "此补充专用 2022 起三层全网格")
    with patch.object(strict, "ROOT", PARENT):
        a = BASE_APPLY(a, early)
    x = load()
    require(
        np.array_equal(a.p.days, x["days"]) and np.array_equal(a.p.codes, x["codes"]),
        "新增风险口径时间或股票错位",
    )
    a.risk.all = a.risk.all | x["close"]
    a.risk.morning = a.risk.morning | x["before"]
    a.p.valid = a.p.valid & ~a.risk.morning
    return a


@contextmanager
def active():
    with (
        patch.object(strict, "ROOT", DIR),
        patch.object(sc, "DIR", DIR / "combined"),
        patch.object(strict, "apply", amended),
        patch.object(gross, "DIR", DIR),
    ):
        yield


def main():
    require(gross.DIR == PARENT, "须以 reviewed strict 运行")
    if sys.argv[1] == "prepare":
        prepare()
        return
    with active():
        sc.main()


if __name__ == "__main__":
    main()
