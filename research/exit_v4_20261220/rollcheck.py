"""重选后使用与固定规则相同的成交压力、同一日期抽样和共同换号。另检验沿用原仓及历史的后两年。"""

from collections import defaultdict

import numpy as np
import pandas as pd

from research.multi_v4_20261220 import metrics

from . import (
    challenge,
    diagnosis,
    family,
    impact,
    inference,
    partial,
    roll,
    stress,
    suite,
)
from . import design as d
from . import (
    finalbook as fb,
)
from . import (
    publication as pub,
)
from . import shocks as sh


def correction(extra=None):
    prior = suite.table("envelope", "multiplicity")
    archive = fb.gather("nav").pivot(index="day", columns="tag", values="nav")
    q = family.contributions(archive.index.to_numpy(), archive.T.to_numpy())
    signs = family.exact.signs(15)
    tags = archive.columns
    assert len(tags) == 940
    rows = []
    for j, k in enumerate(family.RISK):
        current = family.exact.maxima(q[j], np.zeros(15), False)
        peak = np.maximum(current, prior[k + "_joint"].to_numpy())
        if extra is not None:
            peak = np.maximum(peak, family.exact.maxima(extra[j], np.zeros(15), False))
        for ref in (*family.BASES, "Q_KK_even", "J_KK_part50"):
            baseline = q[j, tags.get_loc(ref)]
            h = peak - signs @ baseline
            for tag in pub.AUDIT:
                if tag == ref:
                    continue
                x = q[j, tags.get_loc(tag)] - baseline
                obs = x.sum()
                single = (signs @ x >= obs - 1e-9).mean()
                count = (h >= obs - 1e-9).mean()
                assert count >= single
                rows.append(
                    dict(
                        tag=tag,
                        base=ref,
                        metric=k,
                        delta=obs,
                        positive=(x > 1e-9).sum(),
                        solo=single,
                        corrected=count,
                    )
                )
    out = pd.DataFrame(rows)
    z = out.merge(
        suite.table("correction", "multiplicity"),
        on=["tag", "base", "metric"],
        validate="1:1",
    )
    assert len(z) == (len(pub.TESTED) + len(pub.JOINT) - 1) * 2 * 4
    np.testing.assert_allclose(z.solo_x, z.solo_y)
    assert (z.corrected_x * len(signs) >= np.rint(z.corrected_y * len(signs))).all()
    return out


def tail():
    rows = []
    annual = fb.gather("annual", pub.AUDIT)
    reference = annual[
        (annual["mode"] == "matched") & (annual.origin == d.b.G) & (annual.year >= 2025)
    ]
    for tag, g in fb.split("nav", pub.AUDIT).items():
        g = g.set_index("day").sort_index()
        sub = g.loc[20250101:]
        before = g[g.index < 20250101].iloc[-1]
        v = metrics.measure(sub, before.nav, before.name)
        old = reference[reference.tag == tag]
        assert len(old) == 2
        np.testing.assert_allclose(v["gain"], np.prod(1 + old.gain) - 1, atol=1e-9)
        assert v["n"] == int(old.n.sum()) and v["w"] == int(old.w.sum())
        rows.append(dict(tag=tag, initial=before.held, **v))
    return pd.DataFrame(rows)


def run(env):
    book = roll.attach(env)
    assert set(book) == set(pub.ROLLED)
    picked = suite.table("selected", "roll")
    assert (picked["last"] < picked.applies).all()
    for c in ["removed1", "removed2", "removed3"]:
        assert (
            (picked[c] <= picked["last"])
            & ((picked[c] >= picked.earliest) | picked[c].eq(0))
        ).all()
    data = dict(correction=correction(), tail=tail())
    tags = (*inference.BASES, "Q_KK_even", "J_KK_part50", "J_GK_part50", *book)
    tasks, packed = stress.test(env, tags, fb)
    data.update(tasks)
    data["random_pairs"] = data.pop("relative")
    hist = defaultdict(list)
    for mode in inference.SCENES:
        paths, rows = inference.paths(env, tags, mode, fb, data["scenes"])
        inference.sample(paths, mode, hist)
        hist["annual"].extend(rows)
    data.update({k: pd.DataFrame(rows) for k, rows in hist.items()})
    jobs = sh.Tests(env, tuple(book))
    ledger = fb.split("deals", (*d.OLD, *book))
    data["drop"] = impact.focus(jobs, ledger)
    data["common"] = challenge.shared(sh.Tests(env, (*d.OLD, *book)), ledger)
    data.update(impact.timing(jobs))
    data.update(impact.blocks(jobs, fb))
    data.update(diagnosis.distribution(env, book, fb))
    rows = []
    for tag, p in book.items():
        full = {mode: env.pair(tag, mode=mode) for mode in ("matched", "joint")}
        for mode, name, ratio in partial.TRIALS:
            result = partial.one(env, p, mode, name, ratio, full[mode])[0]
            rows.append(dict(tag=tag, **result))
    data["fractional"] = pd.DataFrame(rows)
    return data, {
        *packed,
        "random_pairs",
        "annual",
        "interval",
        "omit",
        "common",
        "each",
        "single_shift",
        "drop",
        "age_hist",
    }
