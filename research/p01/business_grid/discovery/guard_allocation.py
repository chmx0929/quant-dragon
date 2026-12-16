"""两类技术规则共同预热，模型只接入具有可见历史的时段。"""

from contextlib import contextmanager
from unittest.mock import patch
from time import perf_counter
import argparse
import numpy as np
import pandas as pd
from . import allocations, bank, blend_grid as bg, flow, guarded, recipes, strict
from .common import digest, dump, init, table
from ..settings import require

DIR = guarded.DIR / "allocation"
OLD = ("lagged", "flow")
ML = ("warm", "locked", "fund_warm", "fund_locked")


def before(mode, scope, kind):
    require(kind in OLD, "早期缺少对应模型")
    return strict.entries(mode, scope, "flow_prior" if kind == "flow" else "proxy")


@contextmanager
def prior():
    with bg.active("proxy"), patch.object(bg, "entries", before):
        a = bg.sources("proxy")
        spec = pd.read_csv(guarded.DIR / "switch/early_menu/experts.csv")
        require(len(spec) == 576 and spec.kind.eq("lagged").all(), "早期技术模板变动")
        for mode in spec["mode"].unique():
            q = pd.read_csv(before(mode, "all", "lagged") / "rules.csv")
            alt = pd.read_csv(before(mode, "all", "flow") / "rules.csv")
            q["concept_gate"] = q.concept_gate.map(
                dict(zip(recipes.THEMES, flow.GATES, strict=True))
            )
            q["ranking"] = q.ranking.map(
                dict(zip(recipes.SORT, flow.SCORES, strict=True))
            )
            require(q.equals(alt), "资金和技术序号错位")
        specs = pd.concat([spec, spec.assign(kind="flow")], ignore_index=True)
        # 使用代理情绪重建完整大盘门。账户创建时读取计划，市场判断独立施加。
        b = bank.create(a, specs)
        with np.load(guarded.DIR / "previous/2/series.npz") as src:
            for k in ("picks", "sold"):
                require(
                    np.array_equal(src[k], getattr(b, k)[: len(spec)]),
                    "早期价格规则不一致",
                )
        yield b


@contextmanager
def recent():
    with bg.active("lagged"):
        b = bank.restore("balanced")
        with np.load(guarded.DIR / "switch/technical/outcomes.npz") as src:
            for key in ("picks", "sold"):
                require(
                    np.array_equal(src[key], getattr(b, key)[:576]),
                    "当前价格规则不一致",
                )
        yield b


def observations(b, early):
    start = perf_counter()
    path = DIR / ("prior" if early else "recent")
    table(path / "spec.csv", b.book)
    nav, count, wins = allocations.series(b)
    summary = bank.summarize((nav, count, wins))
    table(path / "summary.csv", pd.concat([b.book, summary], axis=1))
    ii, jj = np.where(b.picks >= 0)
    col = b.picks[ii, jj]
    valid = b.sold[ii, jj] >= 0
    a = b.a
    require(
        not a.risk.all[jj + a.begin, col].any()
        and not a.risk.morning[jj[valid] + a.begin + 1, col[valid]].any(),
        "受限标的进入提案或成交",
    )
    np.savez_compressed(
        path / "history.npz",
        nav=nav,
        n=count,
        w=wins,
        days=b.dates,
        picks=b.picks,
        sold=b.sold,
    )
    checks = []
    if early:
        for i in range(len(b.book)):
            h, o = b.recheck(np.full(b.size[1], i, np.int32))
            require(
                np.allclose(h.nav, nav[i], atol=1.0e-10, rtol=1.0e-10)
                and np.array_equal(h.sells.cumsum(), count[i])
                and (not len(o) or int(o.net.gt(0).sum()) == wins[i, -1]),
                "独立早期价格和资金账户不符",
            )
            checks.append(i)
    else:
        path0 = guarded.DIR / "switch/balanced"
        raw = pd.read_csv(path0 / "singles.csv")
        require(
            np.allclose(raw[bank.DAILY], summary[bank.DAILY]), "与近期独立复核有差异"
        )
    dump(
        path / "audit.json",
        dict(
            early=early,
            sessions=b.size[1],
            plans=len(ii),
            fills=int(valid.sum()),
            extra_checks=len(checks),
            files={
                k: digest(path / k) for k in ("spec.csv", "summary.csv", "history.npz")
            },
        ),
    )
    print(
        path.name,
        len(checks),
        len(summary),
        round(perf_counter() - start, 3),
        flush=True,
    )
    print(
        pd.concat([b.book, summary], axis=1)
        .groupby("kind")[["win", "equity", "dd", "combined"]]
        .median()
        .round(4),
        flush=True,
    )


def main():
    init()
    p = argparse.ArgumentParser()
    p.add_argument("task", choices=["prior", "recent"])
    opt = p.parse_args()
    early = opt.task == "prior"
    with prior() if early else recent() as b:
        observations(b, early)


if __name__ == "__main__":
    main()
