"""P01 候选、买点和卖点全交叉。先在前两段固化补充探索对象，后计算全期表现。"""

from __future__ import annotations

import argparse
from math import sqrt
from pathlib import Path
import numpy as np
import pandas as pd

from research.concept_roles.rotation.common import (
    END,
    POOLS,
    PERIODS,
    COST,
    PRICE_HASH,
    panel,
    read,
    save,
    window,
    digest,
)
from .capture import DEST
from . import integrity, portfolio, policy, group

PICK = DEST / "selection.json"
PRIMARY = (1, 120)
SPECS = ("pool", "buy", "sell")
ROOT = Path(__file__).resolve().parent


def versions():
    return {
        file: digest(ROOT / file)
        for file in (
            "PLAN.md",
            "capture.py",
            "group.py",
            "policy.py",
            "portfolio.py",
            "integrity.py",
            "study.py",
        )
    }


def score(df, period):
    total = df[period + "_total"]
    win = df[period + "_win"].fillna(0)
    dd = df[period + "_dd"]
    ex3 = df[period + "_drop3"]
    return (
        100 * np.log1p(total.clip(lower=-0.99)) / (3 if period == "train" else 1)
        + 80 * (win - 0.5)
        - 70 * dd
        + 20 * ex3.clip(-0.5, 0.5)
    )


def keys(x):
    tests = portfolio.tests_for(x)
    idx = x.pairs[tests[:, 0], 0]
    df = pd.DataFrame({"pool": idx, "buy": tests[:, 1], "sell": tests[:, 2]})
    choices = list(map(tuple, df.to_numpy()))
    index = {key: i for i, key in enumerate(choices)}
    ctrl = np.array([index[policy.independent(*v)] for v in choices])
    df["control"] = ctrl
    df["role"] = df.index != ctrl
    df["changes"] = (df[list(SPECS)] != 0).sum(axis=1)
    df["kind"] = np.select(
        [df.changes == 0, ~df.role, df.changes >= 2, df.pool != 0, df.buy != 0],
        ["original", "control", "joint", "pool", "buy"],
        default="sell",
    )
    return tests, df


def metrics(x, periods):
    tests, df = keys(x)
    result = [df]
    for phase in periods:
        fees = COST + (0.003 if phase == "stress" else 0.0)
        start, end = PERIODS["full" if phase == "stress" else phase]
        values = portfolio.batch(
            x.items, tests, *window(x.p, start, end), sqrt(1 - fees)
        )
        m = pd.DataFrame(values, columns=portfolio.FIELDS)
        m["win"] = m.wins / m.closed.replace(0, np.nan)
        for col in set(portfolio.FIELDS) - {"total", "dd", "drop3", "exposure"}:
            m[col] = m[col].astype(np.int16)
        m = m.drop(columns=["entry_signal_days"])  # 等于 plans
        result.append(m.add_prefix(phase + "_"))
    return pd.concat(result, axis=1)


def select(frame):
    d = frame["peer"][list(SPECS) + ["kind", "changes", "control"]].copy()
    controls = d.control.to_numpy()
    same = d.index.to_numpy() == controls
    for phase, n in (("train", 40), ("screen", 10)):
        valid = np.ones(len(d), bool)
        higher = valid.copy()
        values = []
        for s in POOLS:
            m = frame[s]
            raw = score(m, phase).to_numpy()
            strength = raw + np.clip(raw - raw[controls], -40, 40) * 0.25
            values.append(strength)
            z = m[
                [phase + "_" + u for u in ("total", "dd", "closed", "wins", "drop3")]
            ].to_numpy()
            valid &= (z[:, 2] >= n) & (
                same | np.any(abs(z - z[controls]) > 1e-10, axis=1)
            )
            higher &= (z[:, 0] > z[controls, 0] + 1e-10) & (
                z[:, 1] <= z[controls, 1] + 1e-10
            )
        d[phase] = 0.7 * np.min(values, axis=0) + 0.3 * np.mean(values, axis=0)
        d[phase + "_ok"] = valid
        d[phase + "_improved"] = higher
    d["rating"] = 0.65 * d.train + 0.35 * d.screen
    d["ok"] = d.train_ok & d.screen_ok
    d["improved"] = d.train_improved & d.screen_improved
    chosen = {}
    for phase, g, ok in (("prior", "train", "train_ok"), ("selected", "rating", "ok")):
        for kind in ("pool", "buy", "sell", "joint", "control"):
            eligible = d[d[ok] & (d.kind == kind)].sort_values(
                [g, "changes", *SPECS], ascending=[False, True, True, True, True]
            )
            if eligible.empty:
                continue
            r = eligible.iloc[0]
            spec = [int(r[k]) for k in SPECS]
            chosen[phase + "_" + kind] = dict(
                spec=spec,
                control=list(map(int, policy.independent(*spec))),
                title=portfolio.describe(spec),
                rank_score=float(r[g]),
                eligible=len(eligible),
                improved_count=int(
                    eligible["train_improved" if phase == "prior" else "improved"].sum()
                ),
                improved=bool(r["train_improved" if phase == "prior" else "improved"]),
            )
    return chosen, d


def design():
    if PICK.exists():
        check_lock()
        print("保留现有联动筛选记录")
        return
    p = panel(END)
    integrity.check_inputs(p)
    data = portfolio.make_inputs(p, END)
    inputs = {}
    for name in POOLS:
        x = portfolio.setup(p, data, group.registry(p, name), "standard", *PRIMARY)
        integrity.original(x)
        inputs[name] = metrics(x, ["train", "screen"])
    chosen, d = select(inputs)
    d.to_csv(DEST / "selection.csv", encoding="utf-8-sig", index=False)
    for name in POOLS:
        inputs[name].to_parquet(DEST / f"development_{name}.parquet", index=False)
    save(
        PICK,
        dict(
            selected=chosen,
            code=versions(),
            price=PRICE_HASH,
            files={
                name: digest(DEST / name)
                for name in (
                    "selection.csv",
                    "development_peer.parquet",
                    "development_theme.parquet",
                    "flags_20261204.parquet",
                    "wide_20261204.json",
                )
            },
        ),
    )
    print("补充探索锁定", chosen, flush=True)


def check_lock():
    data = read(PICK)
    if (
        data["price"] != PRICE_HASH
        or data["code"] != versions()
        or any(digest(DEST / name) != v for name, v in data["files"].items())
    ):
        raise ValueError("锁定的筛选、输入或代码已改变")
    return data["selected"]


def full_grid():
    check_lock()
    if not read(DEST / "audit.json")["matched"]:
        raise ValueError("时点或独立重记未通过")
    p = panel(END)
    integrity.check_inputs(p)
    data = portfolio.make_inputs(p, END)
    manifest = []
    for source in POOLS:
        reg = group.registry(p, source)
        for mode in integrity.MODES:
            for lag, age in group.WINDOWS:
                x = portfolio.setup(p, data, reg, mode, lag, age)
                df = metrics(
                    x, ["train", "screen", "review", "full", "stress", "short"]
                )
                if (lag, age) == PRIMARY and mode == "standard":
                    frozen = pd.read_parquet(DEST / f"development_{source}.parquet")
                    pd.testing.assert_frame_equal(
                        df[frozen.columns], frozen, check_exact=True
                    )
                name = f"grid_{mode}_{source}_{lag}_{age}.parquet"
                df.to_parquet(DEST / name, index=False)
                manifest.append(
                    dict(
                        file=name,
                        n=len(df),
                        sha256=digest(DEST / name),
                        mode=mode,
                        source=source,
                        lag=lag,
                        age=age,
                    )
                )
                print(name, len(df), flush=True)
    save(
        DEST / "grid.json",
        dict(
            files=manifest,
            n=sum(v["n"] for v in manifest),
            selection=digest(PICK),
            code=versions(),
        ),
    )


def grid(mode="standard", source="peer", lag=1, age=120):
    path = DEST / f"grid_{mode}_{source}_{lag}_{age}.parquet"
    return pd.read_parquet(path)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("select", "grid"))
    opts = parser.parse_args()
    (design if opts.action == "select" else full_grid)()
