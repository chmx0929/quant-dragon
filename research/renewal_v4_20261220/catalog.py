"""各表一律按相同规则名取参数，先前换股账户始终使用前一轮创建的日程。"""

from __future__ import annotations

import pandas as pd

from . import rules as r
from . import storage


def read():
    return r.load(storage.get("catalog", "policies"))


def ballot():
    z = storage.get("ballot", "compare")
    leaders = storage.get("ballot", "leaders")

    def pick(group, by):
        sig = leaders[(leaders.group == group) & (leaders["by"] == by)]
        return r.parse(z.loc[sig.row.item(), r.COLUMNS])

    return {
        "Peak": pick("all", "score"),
        "B18": pick("simple", "robust"),
        "B20": pick("balanced", "robust"),
        "B35": pick("low", "robust"),
        "Own": pick("own", "robust"),
        "B23": pick("all", "median"),
    }


def lowdim():
    h = storage.get("local", "leaders")
    return {
        (k, group, by): r.parse(t.iloc[0][r.COLUMNS])
        for (k, group, by), t in h[h["rank"] == 1].groupby(
            ["kind", "group", "by"], sort=False
        )
    }


def pack(plans):
    table = pd.DataFrame([row for k, p in plans.items() for row in r.save(k, p)])
    assert r.load(table) == plans
    return table


FOCUS = ("M40", "M45", "N45", "Peak", "P45", "B35", "C45")
DEEP = ("M40", "M45", "N45", "Peak")


def focus():
    z = read()
    return {k: z[k] for k in FOCUS}


def run(data):
    from . import common as c
    from . import inputs, training

    inputs.check()
    x = lowdim()
    p = ballot()
    out = {
        "M40": x["M", "smooth", "stable"],
        "M45": x["M", "all", "stable"],
        "N45": x["M", "own", "stable"],
        **{k + "45": x[k, "all", "stable"] for k in ("P", "G", "H")},
        **{k: p[k] for k in ("B20", "B35", "Peak")},
        "C45": r.C45,
        **{k: v for k, v in training.load().items() if k.startswith("T_")},
    }
    policies = pack(out)
    assert (policies.fast_share == 0).all() and (policies.slow_share > 0).all()
    assert (policies.fund_power > 0).all()
    src = c.strict(data)
    direct = inputs.DIRECT
    control = storage.get("local", "leaders")
    rows = []
    for name, plan in out.items():
        for b, col in [(inputs.FIRST, "reg"), (direct, "auc")]:
            s = c.stats(src, name, plan, b)
            if name in ("M40", "M45", "N45", "P45", "G45", "H45"):
                g = control[(control[r.COLUMNS] == r.vector(plan)).all(axis=1)]
                assert len(g) > 0 and abs(s.gain - g[col].iloc[0]) < 1e-8
            assert s.switch_buys == 0 and s.switched == 0
            rows.append(dict(tag=name, start=b, **s.to_dict()))
    return dict(policies=policies, summary=pd.DataFrame(rows))
