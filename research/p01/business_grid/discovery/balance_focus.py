"""在弱时替换观察方法的独立成交、证据及压力检验。"""

import argparse
from contextlib import contextmanager
from unittest.mock import patch

import numpy as np
import pandas as pd
from . import (
    balance,
    bank,
    nested,
    period_bank as pb,
    rank_focus as rf,
    rank_misses as miss,
    rank_periods as periods,
    rank_proof as rp,
    rank_train as tr,
    roster_semantics,
    single_rank as sr,
)
from ..settings import require
from .common import init

DIR = balance.DIR / "focus"
TARGET = "r23400"
LOW = (
    "r1104",
    "r1140",
    "r1572",
    "r8416",
    "r8420",
    "s6558",
    "s27726",
    "s29238",
    "c59413",
    "s27228",
    "r23400",
    "s510",
)
NAMES = tuple("b_" + k for k in LOW)


def selected(q, dates, radio):
    lookup = q.reset_index().set_index("plan")["index"]
    weak = lookup.loc[list(LOW)].to_numpy(np.int32)
    strong = lookup.loc[TARGET]
    # 使用当时已知的比例决定观察方法，但仍按标准版本控制名次和参与程度。
    points = radio[radio["update"].isin(dates)]
    stamps = points["update"].to_numpy()
    require(
        stamps[0] == dates[0] and (points.through <= points["update"]).all(),
        "观察时间前移",
    )
    gate = (
        points.positive.to_numpy()[np.searchsorted(stamps, dates, "right") - 1]
        > 0.25 + 1e-12
    )
    return np.where(gate, strong, weak[:, None])


def choices(early):
    q, orders, flags, dates = sr.schedules(early)
    q = q[~q.keep_slot].reset_index(drop=True)
    base = max(0, dates.searchsorted("20180101") - 1) if early else 0
    path = selected(q, dates[base:], rp.clock())
    path = np.pad(path, ((0, 0), (base, 0)), mode="edge")
    index = np.arange(len(dates))
    group = q.group.to_numpy()[path]
    gate = q.gate.to_numpy()[path]
    ranks = np.stack([orders[group, i, index] for i in (0, 1)], axis=1)
    valid = flags[gate[:, None, :], ranks, index[None, None, :]] & (ranks >= 0)
    active = np.where(valid, ranks, -1).astype(np.int16)
    return q, dates, path, ranks, valid, active


def route(core, order, flags, radio):
    dates = core.present[0]
    selected_rows = selected(core.policy, dates, radio)
    ix = np.arange(len(dates))
    slots, high = tr.masks(dates, radio)
    indices = order[
        core.policy.group.to_numpy()[selected_rows], slots[0].astype(int), ix
    ]
    valid = flags[core.policy.gate.to_numpy()[selected_rows], indices, ix] & (
        indices >= 0
    )
    return np.where(valid, indices, -1).astype(np.int16), high[0]


@contextmanager
def switch():
    with (
        patch.object(rf, "DIR", DIR),
        patch.object(rf, "WATCH", NAMES),
        patch.object(rf, "NAMES", NAMES),
        patch.object(rf, "choices", choices),
    ):
        yield


def source():
    h = pd.read_parquet(nested.read(balance.DIR, "population.parquet"))
    sub = h[
        (h.begin >= 2022)
        & (h.strong == TARGET)
        & (h.when == balance.WHEN[0])
        & h.weak.isin(LOW)
    ].copy()
    sub["algo"] = "b_" + sub.weak
    require(len(sub) == len(LOW) * 5, "方法遗漏")
    return sub[["algo", "begin", *bank.DAILY]].set_index(["algo", "begin"])


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("mode", choices=["audit", "review", "stress"])
    args = cli.parse_args()
    init()
    with switch():
        if args.mode == "review":
            with patch.object(roster_semantics.roster_audit, "outpath", lambda _: DIR):
                roster_semantics.review("balance")
        elif args.mode == "audit":
            with pb.assets(False) as b:
                rf.evaluate_paths(b, source())
        elif args.mode == "stress":
            with (
                patch.object(periods, "FOCUS", NAMES),
                patch.object(periods, "DIR", balance.DIR / "periods"),
            ):
                periods.run()
            with (
                patch.object(miss, "NAMES", ("online", *NAMES)),
                patch.object(miss, "DIR", balance.DIR / "misses"),
            ):
                miss.main()


if __name__ == "__main__":
    main()
