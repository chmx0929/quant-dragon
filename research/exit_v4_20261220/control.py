"""在同一快慢两侧和配资下开关盈利减仓、亏损减仓和整仓止损。只解释作用，不做事后交易切换。"""

from dataclasses import replace
from itertools import permutations, product

import numpy as np
import pandas as pd

from . import audit, bridge, joint, multiplicity, roll, rollcheck, sequence, suite
from . import compact as co
from . import design as d
from . import engine as e

PIN = "30aa4b08fd630764c6537f9cb889c87dc03df4040872f15b88a1193f2388bba0"
INPUTS = ("first_gain", "first_loss", "hard_stop")
MEASURES = ("log", "dd", "win", "sharpe", "vol", "top3")
HEAD = ["context", "family", "quick", "slow", "level", "share", "mask"]


def backgrounds():
    for fam, quick, slow, level in product(
        d.FAMILY, range(1, 5), range(5, 9), (0, 15, 25)
    ):
        yield (
            ("bridge", fam, quick, slow, level),
            bridge.fixed(fam, "base", slow, quick, level),
        )
    for fam, split in product(d.FAMILY, (0, 100)):
        yield (
            ("drift" if split == 0 else "signal", fam, 5, 7, 0),
            joint.model(fam, split=split),
        )


def rules():
    data = []
    bank = {}
    for case, p in backgrounds():
        field = "right" if p.right.life > p.left.life else "left"
        q = getattr(p, field)
        assert q.life == case[3] and not (q.stop or q.first or q.scaled)
        for size, mask in product((33, 50), range(8)):
            partial = size if mask & 3 else 0
            r = q._replace(
                first=partial,
                win1=int(bool(mask & 1)),
                loss1=int(bool(mask & 2)),
                stop=2 * int(bool(mask & 4)),
                scaled=int(bool(mask)),
            )
            d.check(r)
            v = replace(p, **{field: r})
            data.append((*case, size, mask, bank.setdefault(v, len(bank))))
    assert len(data) == 1600 and len(bank) == 1400
    return pd.DataFrame(data, columns=[*HEAD, "id"]), list(bank)


def modes(env, spec, bank):
    out = []
    t = env.t
    lo = t.day.searchsorted(d.b.G)
    job = co.packs(t, bank)

    def save(v, label):
        g = spec.copy()
        g["mode"] = label
        for i, k in enumerate(co.FIELDS):
            g[k] = v[g.id, i]
        g["log"] = np.log1p(g.gain)
        out.append(g)

    for mode in ("matched", "direct", "joint", "late", "joint_late"):
        current, top = co.evaluate(t, lo, job, env.tr, mode)
        save(current, mode)
        if mode == "matched":
            save(roll.rejected(t, lo, job, env.tr, top), "own3")
            nav = multiplicity.grid(t, env.tr, lo, *job, e.blank(t))
            q = multiplicity.check(
                t.day[lo:], nav, pd.DataFrame(current, columns=co.FIELDS)
            )
    for label in ("early", "long", "recent"):
        start, stop = d.b.WINDOWS[label]
        ix = t.day.searchsorted(start)
        a = sequence.truncate(t, t.day.searchsorted(stop)) if stop else t
        other = co.evaluate(a, ix, co.packs(a, bank), d.atr(a), "matched")[0]
        save(other, label)
    return pd.concat(out, ignore_index=True), q


def verify(env, all_rows, bank):
    a = suite.table("bank", "bridge")
    rows = []
    for label, target in (
        ("matched", "reg"),
        ("long", "long"),
        ("recent", "recent"),
        ("early", "early"),
        ("own3", "reg"),
    ):
        g = all_rows[
            (all_rows.context == "bridge")
            & (all_rows["mode"] == label)
            & all_rows["mask"].isin([0, 7])
        ].copy()
        g["style"] = np.where(g["mask"] == 0, "base", "atr" + g.share.astype(str))
        m = g.merge(
            a[a.window == target],
            on=["family", "quick", "slow", "level", "style"],
            validate="m:1",
        )
        assert len(m) == 384
        keys = (
            (("gain", "after"), ("sharpe", "after_sr"), ("dd", "after_dd"))
            if label == "own3"
            else [(s, s + "_y") for s in ("gain", "dd", "win", "sharpe", "top3")]
        )
        for k, other in keys:
            diff = (m[k + "_x"] - m[other]).abs().max()
            assert diff < 1e-9
            rows.append(dict(mode=label, parameter=k, tests=len(m), error=diff))
    g = all_rows.query(
        "context!='bridge' and mode=='matched' and mask==0 and share==33"
    )
    check = suite.table("overview", "joint").set_index("tag")
    for r in g.itertuples():
        name = joint.name(r.family, 0 if r.context == "drift" else 100)
        for k in ("gain", "dd", "win", "sharpe", "top3"):
            assert abs(getattr(r, k) - check.at[name, k]) < 1e-9
    # 边际场景中最容易混淆的是先止损再减、先减后止与同日到期。逐份用独立账复核中心样本。
    test = all_rows[
        (all_rows["mode"] == "matched")
        & (
            (all_rows.context != "bridge")
            | ((all_rows.quick == 2) & (all_rows.slow == 6) & (all_rows.level == 25))
        )
    ]
    for ix in test.id.unique():
        g = env.pair(bank[ix])
        u = test[test.id == ix].iloc[0]
        np.testing.assert_allclose(
            [g[1][k] for k in ("gain", "dd", "sharpe")],
            [u.gain, u.dd, u.sharpe],
            atol=1e-9,
        )
        audit.validate(env, bank[ix], view=g)
    return pd.DataFrame(rows)


def attribution(result):
    key = ["mode", *HEAD[:-1]]
    table = result.set_index([*key, "mask"], verify_integrity=True)[list(MEASURES)]
    lookup = [table.xs(i, level=-1).sort_index() for i in range(8)]
    levels = [v.to_numpy() for v in lookup]
    marginals = np.zeros((3, *levels[0].shape))
    for order in permutations(range(3)):
        current = 0
        for ix in order:
            nextstep = current | (1 << ix)
            marginals[ix] += (levels[nextstep] - levels[current]) / 6
            current = nextstep
    np.testing.assert_allclose(
        marginals.sum(axis=0), levels[-1] - levels[0], atol=1e-10
    )
    return pd.concat(
        [
            pd.DataFrame(m, index=lookup[0].index, columns=MEASURES)
            .reset_index()
            .assign(item=k)
            for k, m in zip(INPUTS, marginals, strict=True)
        ],
        ignore_index=True,
    )


def run(env):
    d.verify("CONTROL_PLAN.md", PIN)
    spec, bank = rules()
    result, table = modes(env, spec, bank)
    print("三项独立开关", len(bank), len(result), flush=True)
    checked = verify(env, result, bank)
    adjusted = rollcheck.correction(table)
    compared = suite.table("correction", "rollcheck").merge(
        adjusted, on=["tag", "metric", "base"], validate="1:1"
    )
    assert len(compared) == len(adjusted)
    assert (np.rint(compared.corrected_x * 32768) <= compared.corrected_y * 32768).all()
    return dict(
        surface=result, check=checked, marginal=attribution(result), correction=adjusted
    ), {"surface", "marginal"}
