"""固定十日活跃和 40 分过渡半宽，展示已有资金位置的斜率、调拨贡献与换入依赖。"""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pandas as pd

from . import capital, credible, graded, inputs, ledger, storage, stress
from . import engine as e
from . import rules as r


def levels(data):
    templates = graded.source()
    for t, k in (("H10", "L"), ("U80", "L_U")):
        p = templates[t]
        for b in range(0, 46, 5):
            label = f"L{b}" + ("_U" if k == "L_U" else "")
            q = capital.daily(data, p, capital.funds(data, [(1, 40, b)])[0])
            yield label, t, b, p, q


def starts(data):
    today = data.days
    initial = data.lo()
    slots = np.unique(today[initial:] // 100, return_index=True)[1] + initial
    for i in slots:
        if i + 242 <= len(today):
            yield (
                today[i],
                today[i + 241],
                today[i + 242] if i + 242 < len(today) else None,
            )


def switches(sample, p, kind, t, b, k, orig):
    st, g = orig[:2]
    everything = e.faults(sample.t)
    everything[:, 3] = 1
    cases = {"remove_all": everything}
    for d in g.index[g.swap_orders > 0]:
        mask = e.faults(sample.t)
        mask[sample.lo(d), 7] = 1
        cases[str(sample.days[sample.lo(d) + 1])] = mask
    for day, ev in cases.items():
        result = e.run(sample, p, shock=ev)
        if day != "remove_all":
            np.testing.assert_allclose(
                g.loc[g.index < int(day), "nav"],
                result[1].loc[result[1].index < int(day), "nav"],
                atol=1e-10,
            )
        yield dict(
            tag=k,
            source=kind,
            root=t,
            amplitude=b,
            intervention=day,
            log=np.log1p(st.gain) - np.log1p(result[0].gain),
            gain=result[0].gain,
            dd=result[0].dd,
            sharpe=result[0].sharpe,
        )


def transfers(sample, p, old, kind, t, b, k, orig):
    s, g = orig[:2]
    # 收益相对资金各半的全部变化可以分给相邻两次调拨间的持有期。
    equal = replace(old, funds=r.Funds())
    base = e.run(sample, equal)[1]
    for field in ("held", "buys", "n", "reset", "plan", "swap_buys"):
        np.testing.assert_array_equal(base[field], g[field])
    delta = np.diff(np.log(np.r_[1.0, g.nav / base.nav]))
    ids = np.flatnonzero(g.reset.values > 0)
    total = 0.0
    for i, j in zip(ids, np.r_[ids[1:], len(g) - 1], strict=True):
        contribution = delta[i + 1 : j + 1].sum()
        total += contribution
        yield dict(
            tag=k,
            root=t,
            source=kind,
            amplitude=b,
            signal=g.index[i],
            last=g.index[j],
            fast=g.left_w.iloc[i],
            log=contribution,
        )
    np.testing.assert_allclose(
        total, np.log1p(s.gain) - np.log(base.nav.iloc[-1]), atol=1e-9
    )


def run(data, early):
    main = []
    changes = []
    orders = []
    periods = []
    years = []
    fresh = credible.strict(data)
    ref = storage.get("capital", "grid")
    x = ref[
        (ref.width == 40) & (ref.view == 1) & (ref.power > 0) | (ref.power == 0)
    ].set_index(["tag", "power", "origin", "mode"])
    assert x.index.is_unique
    for sample, source, begin, end, mode in (
        (early, "early", 20110101, 20170101, "matched"),
        (data, "past", 20170101, 20230101, "matched"),
        (data, "main", inputs.FIRST, None, "matched"),
        (fresh, "strict", inputs.FIRST, None, "matched"),
        (fresh, "recent", inputs.DIRECT, None, "matched"),
        (fresh, "strict_late", inputs.FIRST, None, "joint_late"),
        (data, "hard", inputs.FIRST, None, "hard"),
    ):
        for k, t, b, anchor, model in levels(sample):
            run = e.run(sample, model, begin, mode, end=end)
            s, g = run[:2]
            meta = dict(tag=k, root=t, amplitude=b, source=source)
            if source in ("early", "past", "main"):
                np.testing.assert_allclose(
                    s.to_numpy(),
                    x.loc[(t, b, begin, mode), e.FIELDS].to_numpy(float),
                    atol=1e-9,
                )
            main.append(dict(**meta, **s.to_dict()))
            years.extend(
                ledger.annual(k, ledger.record(g), root=t, amplitude=b, source=source)
            )
            if source not in ("main", "strict"):
                continue
            changes.extend(transfers(sample, model, anchor, source, t, b, k, run))
            orders.extend(switches(sample, model, source, t, b, k, run))
            for start, stop, bound in starts(sample):
                now = e.run(sample, model, start=start, end=bound)[0]
                periods.append(
                    dict(**meta, start=start, last=stop, **now[stress.CUT].to_dict())
                )
        print("调拨敏感性", source, flush=True)
    return dict(
        curve=pd.DataFrame(main),
        transfer=pd.DataFrame(changes),
        miss=pd.DataFrame(orders),
        annual=pd.DataFrame(years),
        windows=pd.DataFrame(periods),
    )
