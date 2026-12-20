"""追踪同时达到双 K 四日四项数值的位置，区分参数重复、交易相同和实际改善。"""

import numpy as np
import pandas as pd

from . import (
    audit,
    family,
    suite,
)
from . import (
    compact as co,
)
from . import (
    design as d,
)
from . import (
    engine as e,
)
from . import finalbook as fb
from . import (
    frontier as f,
)

KK = "Four_H_Kpair"


def run(env):
    reference = fb.overview().loc[KK]
    counts = suite.table("counts", "frontier")
    scope = counts[(counts.rule == "full") & counts[KK].gt(0)]
    wanted = {(r.grid, r.case): getattr(r, KK) for r in scope.itertuples()}
    t = env.t
    lo = t.day.searchsorted(d.b.G)
    rows = []
    index = {}
    for name, key, lft, rgt, w, specific in family.grids():
        if (name, key) not in wanted:
            continue
        before = len(rows)
        raw, months, weights = f.panel(t, np.array(lft + rgt, float), lo, w, env.tr)
        a = np.arange(len(lft))
        b = np.arange(len(rgt)) + len(lft)
        pairs = (
            np.column_stack((a, b))
            if specific
            else np.column_stack((np.repeat(a, len(b)), np.tile(b, len(a))))
        )
        for i in range(0, len(pairs), 8192):
            sub = pairs[i : i + 8192]
            v, err = f.blocks(raw, sub, months, weights, len(t.day) - lo)
            assert err < 1e-8
            improve = np.stack(
                [
                    v[:, :, 1] - reference.gain,
                    reference.dd - v[:, :, 2],
                    v[:, :, 3] - reference.sharpe,
                    v[:, :, 5] - reference.win,
                ]
            )
            for j, h in np.argwhere(improve.min(0) >= -1e-9):
                left, right = int(sub[j, 0]), int(sub[j, 1] - len(lft))
                p = f.policy(name, key, lft, rgt, w, left, right, h)
                rows.append(
                    dict(
                        grid=name,
                        case=key,
                        idx_l=left,
                        idx_r=right,
                        weight=h,
                        id=index.setdefault(p, len(index)),
                        better=int((improve[:, j, h] > 1e-9).sum()),
                        **dict(zip(f.COLUMNS, v[j, h], strict=True)),
                        **f.encode(p),
                    )
                )
        assert len(rows) - before == wanted[name, key]
        print(name, key, len(rows) - before, flush=True)
    assert len(rows) == sum(wanted.values()) == 34
    matches = pd.DataFrame(rows)
    bank = list(index)
    # 对原四日参数作同一成交冲击，不把改变持有期限和跳过成交日混为一谈。
    origin = d.baseline("KK")
    job = co.packs(t, [origin, *bank])
    shots = []
    for mode in (
        "matched",
        "direct",
        "joint",
        "late",
        "joint_late",
        "delay6",
        "delay_one",
    ):
        event = e.blank(t)
        if mode == "delay6":
            event[:, 3] = 106
        if mode == "delay_one":
            event[t.day.searchsorted(20241014), 3] = 1
        stats = co.evaluate(
            t, lo, job, env.tr, "matched" if mode.startswith("delay") else mode, event
        )[0]
        for j, row in enumerate(stats):
            shots.append(
                dict(id=j - 1, mode=mode, **dict(zip(co.FIELDS, row, strict=True)))
            )
    proof = pd.DataFrame(shots)
    groups = []
    curves = []
    prior = fb.gather("nav", [KK]).sort_values("day").nav.to_numpy()
    for j, p in enumerate([origin, *bank]):
        g, stats, *_ = env.pair(p)
        if j == 0:
            np.testing.assert_allclose(prior, g.nav, atol=1e-9)
        rec = proof[(proof.id == j - 1) & (proof["mode"] == "matched")].iloc[0]
        for field in ("gain", "dd", "win", "sharpe", "n"):
            assert abs(stats[field] - rec[field]) < 1e-9
        if j:
            sample = matches[matches.id == j - 1].iloc[0]
            np.testing.assert_allclose(
                [sample[k] for k in ("gain", "dd", "win", "sharpe", "top3")],
                [rec[k] for k in ("gain", "dd", "win", "sharpe", "top3")],
                atol=1e-9,
            )
        audit.validate(env, p)
        daily = g.nav.to_numpy()
        same = next(
            (
                i
                for i, x in enumerate(curves)
                if np.allclose(x, daily, rtol=0, atol=1e-9)
            ),
            len(curves),
        )
        if same == len(curves):
            curves.append(daily)
        delta = daily / np.r_[1.0, daily[:-1]] - prior / np.r_[1.0, prior[:-1]]
        where = np.flatnonzero(abs(delta) > 1e-9)
        groups.append(
            dict(
                id=j - 1,
                curve=same,
                changed=len(where),
                first=int(g.index[where[0]]) if len(where) else 0,
            )
        )
    return dict(matches=matches, curves=pd.DataFrame(groups), scenes=proof), set()
