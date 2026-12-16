"""在开放买卖点矩阵上加入同日行业、行业同伴和线上原门槛对照。"""

import argparse
from contextlib import contextmanager
import sys
from unittest.mock import patch

import numpy as np
import pandas as pd
from numba import njit

from .. import peers
from ..settings import require
from . import (
    independent,
    panel,
    factors,
    priority,
    plans,
    gross,
    gross_sweep,
    gross_verify,
    gross_frontier,
    local_choice,
    manual,
    links,
    semantic,
)
from .common import init, table, digest, dump


DIR = semantic.DIR / "industry"
MODES = ("industry", "peer_industry", "deployed", "qualified")
SOURCE = panel.assets
ALIGN = panel.aligned


@njit(cache=True)
def intersect(
    day, code, wave, age, groups, valid, returns, residual, cols, times, invalid
):
    result = np.zeros((len(day), 6), np.float32)
    for i in range(len(day)):
        t = day[i]
        j = code[i]
        k = groups[t, j]
        w = wave[i]
        if k < 0 or w < 0:
            continue
        n = 0
        total = 0.0
        up = 0
        a = b = -2.0
        for u in range(cols.shape[1]):
            h = cols[w, u]
            if h < 0:
                break
            if (
                h == j
                or groups[t, h] != k
                or not valid[t, h]
                or invalid[t, h] >= times[w]
            ):
                continue
            n += 1
            total += returns[t, h]
            up += int(returns[t, h] > 1e-10)
            rho = priority.corr2(residual, t, j, h, 40)
            if rho > a:
                b = a
                a = rho
            elif rho > b:
                b = rho
        if n:
            result[i, 0] = n
            result[i, 1] = a
            result[i, 2] = b
            result[i, 3] = total * 100 / n
            result[i, 4] = up / n
            result[i, 5] = int(age[i] <= 60 and b >= 0.35)
    return result


def build():
    a = SOURCE()
    p = a.p
    with patch.object(independent, "AUD", DIR):
        exposure, bars = independent.grouped(p)
    names = sorted(bars)
    col = {k: i for i, k in enumerate(names)}
    close = np.stack([bars[x][-1] for x in names], axis=1)
    groups = np.full((len(p.days), len(p.codes)), -1, np.int16)
    enable = np.zeros_like(groups, dtype=bool)
    for t in range(a.begin, a.stop):
        bull = bool(a.market.bull.iat[t - a.begin])
        accepted = {
            k: independent.sector(t, bar, bull)
            for k, bar in bars.items()
        }
        for j, k in exposure[t].items():
            if not k or k not in col or bars[k][2][t] < 5:
                continue
            label = col[k]
            if not np.isfinite(close[t, label]) or not np.isfinite(
                close[t - 20, label]
            ):
                continue
            groups[t, j] = label
            if accepted[k] is not None:
                low = accepted[k][0]
                enable[t, j] = 0 < p.adj[low, j] <= p.adj[t, j]
    table(DIR / "industry.csv", pd.DataFrame(dict(name=names)))
    x = pd.read_csv(independent.AUD / "industry_candidates.csv", dtype={"day": str})
    require(enable[x.t, x.j].all(), "行业基准门槛未覆盖原候选")
    require(
        np.array_equal(np.asarray(names)[groups[x.t, x.j]], x.sector), "行业主键变化"
    )
    np.savez_compressed(DIR / "series.npz", close=close, groups=groups, enabled=enable)
    reg = peers.registry(p, a.waves)
    valid = p.available & p.bounded & np.isfinite(p.ret)
    residual = priority.residual(p)
    records = []
    for t, end in links.blocks(p):
        block = panel.block(a, t)
        day = block.t.to_numpy(np.int32)
        stock = block.j.to_numpy(np.int32)
        v = intersect(
            day,
            stock,
            block.wave.to_numpy(),
            block.age.to_numpy(),
            groups,
            valid,
            p.ret,
            residual,
            reg.cols,
            reg.times,
            reg.invalid,
        )
        file = DIR / f"intersection_{t}.npy"
        np.save(file, v)
        records.append(
            dict(
                start=t,
                stop=end,
                n=len(day),
                assigned=int((groups[day, stock] >= 0).sum()),
                same=int((v[:, 0] > 0).sum()),
                sha=digest(file),
            )
        )
    z = pd.DataFrame(records)
    table(DIR / "inventory.csv", z)
    info = dict(
        n=int(z.n.sum()),
        classified=int(z.assigned.sum()),
        same=int(z.same.sum()),
        industries=len(names),
        fixed=len(x),
        source=digest(DIR / "series.npz"),
    )
    dump(DIR / "coverage.json", info)
    print(info, flush=True)


def load(a=None):
    if a is None:
        a = SOURCE()
    with np.load(DIR / "series.npz") as d:
        a.group_class = d["groups"]
        a.class_gate = d["enabled"]
        a.raw_levels = d["close"]
    a.class_names = pd.read_csv(DIR / "industry.csv").name.tolist()
    a.concept = factors.concepts(a.raw_levels)
    a.inventory = pd.read_csv(DIR / "inventory.csv").set_index("start")
    a.deploy = a.class_gate.copy()
    a.deploy[a.market.loc[a.market.bull.eq(1), "t"].to_numpy()] = False
    return a


def aligned(a, q, mode, scope="all"):
    require(mode in MODES, "未知行业对照")
    day = q.t.to_numpy(int)
    code = q.j.to_numpy(int)
    keep = a.group_class[day, code] >= 0
    if mode == "deployed":
        keep &= a.deploy[day, code]
    if mode == "qualified":
        keep &= a.class_gate[day, code]
    f = None
    if mode == "peer_industry":
        src = DIR / f"intersection_{day.min()}.npy"
        require(digest(src) == a.inventory.at[day.min(), "sha"], "交集缓存变化")
        f = np.load(src)
        keep &= f[:, 0] > 0
    z = q.loc[keep].copy()
    cols = z.j.to_numpy(int)
    t = z.t.to_numpy(int)
    z["plain"] = a.group_class[t, cols]
    if f is None:
        return ALIGN(a, z, "plain", scope)
    for j, attr in enumerate(["same", "rho1", "rho2", "same_ret", "same_up", "clear"]):
        z[attr] = f[keep, j]
    z["clear"] = z.clear.astype("int8")
    z["k"] = z.plain
    z["proof"] = 0
    return ALIGN(a, z, "priority", scope)


class Comparison(manual.Account):
    def __init__(self, a):
        super().__init__(a)
        self.index = a.raw_levels
        self.names = a.class_names


@contextmanager
def apply():
    with (
        patch.object(panel, "assets", load),
        patch.object(panel, "aligned", aligned),
        patch.object(plans, "DIR", gross.DIR / "entries_industry"),
        patch.object(manual, "Account", Comparison),
    ):
        yield


def main():
    c = argparse.ArgumentParser()
    c.add_argument(
        "task", choices=["build", "plans", "sweep", "check", "front", "local"]
    )
    c.add_argument("--modes", nargs="+", default=MODES, choices=MODES)
    c.add_argument("--pool", default="all")
    c.add_argument("--batch", type=int, default=128)
    c.add_argument("--limit", type=int, default=0)
    opt = c.parse_args()
    init()
    if opt.task == "build":
        return build()
    with apply():
        if opt.task == "plans":
            a = panel.assets()
            for mode in opt.modes:
                plans.create(a, mode, opt.pool)
        elif opt.task == "sweep":
            opt.kind = "industry"
            gross_sweep.run(opt)
        else:
            sys.argv = [
                "industry",
                "--pool",
                opt.pool,
                "--kind",
                "industry",
                "--modes",
                *opt.modes,
            ]
            {"check": gross_verify, "front": gross_frontier, "local": local_choice}[
                opt.task
            ].main()
