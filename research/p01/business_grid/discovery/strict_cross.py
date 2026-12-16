"""原三层全网格复用相同报价。盘后按计划日期排查、早间仅取消，不改变原选股顺序。"""

import argparse
from contextlib import contextmanager
from shutil import copyfile
import json
from types import SimpleNamespace
from unittest.mock import patch
import numpy as np
import pandas as pd
from .. import audit, design, events, full_cross as fc
from ..settings import require
from . import (
    bridge,
    combined,
    crossover,
    gross,
    pool,
    priority,
    reviewed,
    static_review,
    strict,
    three,
)
from .common import table, init, dump, digest

SRC = reviewed.DEST / "combined"
DIR = strict.ROOT / "combined"
MODES = tuple(
    m
    if m == "online"
    else m.removeprefix("static_")
    if m.startswith("static_")
    else "recent_" + m
    for m in three.MODES
)


def close_and_open(p):
    flags = pool.load(p)
    old = flags.all
    raw = p.valid
    strict.apply(SimpleNamespace(risk=flags, p=p), False)
    p.valid = raw
    return flags, old


def original(mode):
    return SRC / (mode + ".parquet")


def compare_tapes(a, flags, old, mode, grid):
    if mode.startswith("recent_"):
        q = pd.read_parquet(original(mode))
    else:
        q = crossover.choice(a, mode)
    t, j = a.df.loc[q.index, ["t", "j"]].to_numpy(int).T

    def trace(selected, early):
        active = q[~selected[t, j]]
        with patch.object(events, "universe", lambda *_: active):
            x = crossover.apply_cut(events.tape(a, mode, stock=True), selected)
            z = crossover.apply_cut(events.tape(a, mode), selected)
        # 这里只改开盘可执行性，绝不把晚间提案改成别的股票。
        ix, col = x.signals.T
        overnight = 0
        for book in (x, z):
            stamps, cols = book.signals.T
            for i in range(3):
                position = (stamps + i + 1, cols)
                if early:
                    affected = flags.morning[position]
                    if book is x:
                        overnight += int(
                            (affected & (x.buy_args[6][:, i] < 99999)).sum()
                        )
                    book.buy_args[6][affected, i] = 99999.0
        key = fc.grid_hash(x, *grid)
        daily, orders = audit.trace(z, cost=0.0)
        return key, len(ix), overnight, daily, orders

    before = trace(old, False)
    valid = audit.valid_open
    with patch.object(
        audit,
        "valid_open",
        lambda p, t, j, cap=None: (cap is None or not flags.morning[t, j])
        and valid(p, t, j, cap),
    ):
        after = trace(flags.all, True)
    base = pd.read_csv(SRC / "fixed/summary.csv", float_precision="round_trip")
    gold = base[
        (base.algo == mode)
        & (base.book == "base")
        & (base["pool"] == "all")
        & (base.market == "full")
    ].iloc[0]
    oldval = gross.split(*before[-2:])
    newval = gross.split(*after[-2:])
    require(
        all(abs(oldval[k] - gold[k]) < 1.0e-9 for k in gross.METRICS),
        "原三层的固定坐标不符 " + mode,
    )
    result = dict(algo=mode, book="base", pool="all", market="full", **newval)
    report = dict(
        algo=mode,
        old=before[0],
        new=after[0],
        same=before[0] == after[0],
        before=before[1],
        after=after[1],
        veto=after[2],
        fixed_changed=not np.allclose(
            before[3].nav, after[3].nav, rtol=0, atol=1.0e-12
        ),
    )
    return report, result, after[-2:]


def prepare():
    a = events.assets()
    events.with_book(a, "base")
    flags, old = close_and_open(a.p)
    records = []
    summary = []
    accounts = []
    orders = []
    grid = design.grid("strategy")
    with patch.object(priority, "DIR", static_review.DIR):
        for mode in MODES:
            detail, result, (h, o) = compare_tapes(a, flags, old, mode, grid)
            records.append(detail)
            summary.append(result)
            accounts.append(h.assign(algo=mode))
            orders.append(o.assign(algo=mode))
            print(
                mode,
                detail["same"],
                detail["before"] - detail["after"],
                detail["veto"],
                detail["fixed_changed"],
                flush=True,
            )
            if mode.startswith("recent_"):
                DIR.mkdir(parents=True, exist_ok=True)
                copyfile(original(mode), DIR / (mode + ".parquet"))
    main = summary[0]
    online = pd.read_csv(
        strict.ROOT / "fixed/controls.csv", float_precision="round_trip"
    ).iloc[0]
    require(
        all(abs(main[k] - online[k]) < 1.0e-9 for k in gross.METRICS),
        "基准交叉引擎不符",
    )
    table(DIR / "fixed/summary.csv", pd.DataFrame(summary))
    table(DIR / "fixed/changes.csv", pd.DataFrame(records))
    table(DIR / "fixed/orders.parquet", pd.concat(orders, ignore_index=True))
    table(DIR / "fixed/accounts.parquet", pd.concat(accounts, ignore_index=True))
    files = [
        DIR / "fixed/summary.csv",
        DIR / "fixed/changes.csv",
        *[DIR / (m + ".parquet") for m in MODES if m.startswith("recent_")],
    ]
    dump(DIR / "locked.json", {str(f.relative_to(DIR)): digest(f) for f in files})


def validate(folder):
    require(folder == DIR, "请求目录并非严格网格")
    info = json.loads((DIR / "locked.json").read_bytes())
    for path, value in info.items():
        require(digest(DIR / path) == value, "严格网格来源变化 " + path)


@contextmanager
def setup():
    constructor = events.assets
    valid = audit.valid_open

    def assets():
        a = constructor()
        flags, _ = close_and_open(a.p)
        a.p.entry_morning = flags.morning
        a.gap[flags.morning] = 99999.0
        a.p.checked_flags = flags
        return a

    def check(p, t, j, cap=None):
        return (cap is None or not p.entry_morning[t, j]) and valid(p, t, j, cap)

    with (
        patch.object(three, "prepare", validate),
        patch.object(events, "assets", assets),
        patch.object(audit, "valid_open", check),
    ):
        with combined.use():
            original = pool.load

            # 在 assets 内仍由原始快照构造风险表。外部按证券面板读取已加严的同一份掩码。
            def resolved(p):
                return p.checked_flags if hasattr(p, "checked_flags") else original(p)

            with patch.object(pool, "load", resolved):
                yield


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("task", choices=["prepare", "cpu", "control", "gpu", "compare"])
    cli.add_argument("--pool", default="all", choices=["all"])
    cli.add_argument("--modes", nargs="+", default=three.MODES, choices=three.MODES)
    cli.add_argument("--limit", default=0, type=int)
    opt = cli.parse_args()
    init()
    require(gross.DIR == strict.ROOT, "需以 reviewed strict 运行")
    if opt.task == "prepare":
        prepare()
    else:
        with setup():
            bridge.cross(opt)


if __name__ == "__main__":
    main()
