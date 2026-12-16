"""在同一增强风险口径重训扩窗、冻结和资金流模型。训练集不限定名义股价和成交规模。"""

from contextlib import contextmanager
from importlib import import_module
import sys
from unittest.mock import patch
import numpy as np
import pandas as pd

from . import (
    bank,
    blend_grid as bg,
    capital_menu,
    enriched,
    gross,
    guarded,
    lagged,
    machine,
    panel,
    prior_features as pf,
    strict,
)
from .common import init, digest, dump
from ..settings import require

DIR = guarded.DIR
META = "t j theme age strong weak clear verified amount r1 c_r1 c_r5 c_ma20 companions participation corr_best".split()


def apply(a, early):
    if not early:
        return guarded.amended(a, False)
    with patch.object(strict, "ROOT", guarded.PARENT):
        a = guarded.BASE_APPLY(a, True)
    close, morning = next(
        q
        for i, (_, q) in enumerate(enriched.exclusions(a, "verified"))
        if i == guarded.CASE
    )
    a.risk.all |= close
    a.risk.morning |= morning
    a.p.valid &= ~morning
    return a


def dataset(a, mode, scope):
    prices = machine.labels.quotes(a.p)
    chunks = []
    data = []
    for z in panel.slices(a, mode, scope):
        if not len(z):
            continue
        z = z.reset_index(drop=True)
        # 保留所有通过硬性资格的股票。特征缺失时由模型的缺失值分支处理。
        z["mv"] = z.mv.mask(z.mv <= 0)
        features = machine.features(a, z)
        features[np.isinf(features)] = np.nan
        chunks.append(features)
        meta = z[META].copy()
        t = z.t.to_numpy(int)
        j = z.j.to_numpy(int)
        require(not a.risk.all[t, j].any(), "学习面板含受限股票")
        for h in (1, 3, 7):
            y, seen, executed = machine.labels.target(a.p, prices, t, j, h, 300)
            require(
                not a.risk.morning[t[executed] + 1, j[executed]].any(),
                "成交标签包含开盘前应取消的买入",
            )
            meta["y" + str(h)] = y.astype(np.float32)
            meta["seen" + str(h)] = seen.astype(np.int16)
        data.append(meta)
    values = pd.concat(data, ignore_index=True)
    x = np.ascontiguousarray(np.vstack(chunks))
    require(
        len(x) == len(values)
        and not np.isinf(x).any()
        and not values.duplicated(["t", "j"]).any()
        and values.t.is_monotonic_increasing,
        "模型输入异常",
    )
    return x, values


@contextmanager
def active():
    require(
        strict.ROOT == guarded.PARENT and gross.DIR == guarded.PARENT,
        "应从 reviewed strict 启动",
    )
    with (
        patch.object(strict, "ROOT", DIR),
        patch.object(lagged, "ROOT", DIR),
        patch.object(pf, "ENTRIES", DIR / "entries_past"),
        patch.object(gross, "DIR", DIR),
        patch.object(strict, "apply", apply),
        patch.object(machine, "dataset", dataset),
    ):
        yield


def setup(early):
    baseline = (
        guarded.PARENT / "roster/verified/2/execution.npz"
        if not early
        else guarded.DIR / "previous/2/series.npz"
    )
    strict.generate(early)
    tag = "early_menu" if early else "technical"
    with np.load(baseline) as x, np.load(DIR / "switch" / tag / "outcomes.npz") as y:
        for key in ("picks", "sold"):
            require(np.array_equal(x[key], y[key]), "增强口径的技术规则不符 " + key)
    print(tag, "matched", digest(baseline), flush=True)


def full_bank():
    with bg.active("lagged"):
        a = bg.sources("lagged")
        spec = capital_menu.details(a)
        current = bank.create(a, spec)
        bank.store_set(current, "balanced", check=len(spec))
        counts = []
        for name, part in spec.groupby("kind"):
            idx = part.index.to_numpy()
            ii, jj = np.where(current.picks[idx] >= 0)
            j = current.picks[idx[ii], jj]
            ok = current.sold[idx[ii], jj] >= 0
            require(
                not a.risk.all[jj + a.begin, j].any()
                and not a.risk.morning[jj[ok] + a.begin + 1, j[ok]].any(),
                "训练池或执行池风险不符",
            )
            counts.append(
                dict(name=name, n=len(part), plans=len(ii), executable=int(ok.sum()))
            )
        dump(DIR / "switch/balanced/scopes.json", dict(rules=counts))
        print(counts, flush=True)


def main():
    init()
    step = sys.argv.pop(1)
    with active():
        if step == "setup":
            setup("--early" in sys.argv)
        elif step == "book":
            full_bank()
        else:
            require(
                step
                in (
                    "extended_ml",
                    "fund_model",
                    "gross_ml",
                    "refit",
                    "flow",
                    "blend_grid",
                    "guard_allocation",
                    "guard_transfer",
                    "guard_robust",
                    "guard_eval",
                ),
                "任务名错误",
            )
            import_module("." + step, __package__).main()


if __name__ == "__main__":
    main()
