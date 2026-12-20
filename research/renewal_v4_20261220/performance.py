"""统一年度与分段统计。重启与连续账户分列，回撤把上期期末放入首个峰值。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from research.exit_v4_20261220 import accounts
from research.multi_v4_20261220 import metrics
from research.rotation_v4_20261220 import ledger as old

from . import catalog, inputs, integrity, storage
from . import common as c
from .inputs import DIRECT, FIRST, OLD


def note(stat, g, **info):
    x = metrics.measure(g)
    keys = "n gain dd win sharpe vol worst".split()
    for j in keys:
        if np.isfinite(x[j]):
            np.testing.assert_allclose(x[j], stat[j], rtol=0, atol=1.0e-9)
    assert (
        g.cash.min() >= -1.0e-9
        and (g.used <= g.locked.shift(fill_value=0.0) + 1.0e-9).all()
    )
    assert g.gross.max() <= 1.0 + 1.0e-9
    return dict(
        **info,
        **x,
        top1=stat.top1,
        top3=stat.top3,
        extend=stat.extended,
        switches=stat.switch_buys,
        efficiency=np.log1p(stat.gain) * 242 / len(g) / max(1.0e-9, x["mean_gross"]),
    )


def continuous(out, tag, g):
    for cut in (DIRECT, 20260101):
        old0 = g.loc[g.index < cut]
        new = g.loc[g.index >= cut]
        row = metrics.measure(new, old0.nav.iloc[-1], old0.index[-1])
        out["carry"].append(
            dict(
                tag=tag,
                cut=cut,
                at_start=old0.held.iloc[-1],
                before=old0.nav.iloc[-1],
                **row,
            )
        )


def simulate(data, raw, book):
    out = c.collection()
    base = c.base(data)
    plans = {**base, **book}
    src = c.strict(data)
    legacy = c.raw(data)
    prior = storage.get("reference", "annual")
    for label, x, b in (
        ("strict", src, FIRST),
        ("recent", src, DIRECT),
        ("main", legacy, FIRST),
        ("recent_original", legacy, DIRECT),
    ):
        for tag, p in plans.items():
            stat, g, t = c.details(x, tag, p, raw, b)
            info = dict(tag=tag, sample=label)
            out["summary"].append(note(stat, g, **info))
            years = pd.DataFrame(old.annual(tag, g, sample=label))
            out["annual"].append(years)
            if tag in OLD:
                y = prior[(prior.tag == tag) & (prior["sample"] == label)]
                for col in [
                    "year",
                    "gain",
                    "dd",
                    "win",
                    "w",
                    "n",
                    "sharpe",
                    "cumulative",
                ]:
                    np.testing.assert_allclose(
                        years[col], y[col], rtol=0, atol=1.0e-9, equal_nan=True
                    )
            out["account"].append(dict(**info, **c.verify(x, tag, p, raw, b)))
            for table, d in t.items():
                if label == "recent_original" and table not in ("deals", "nav"):
                    continue
                out[table].append(d.assign(**info))
            if label == "strict":
                continuous(out, tag, g)
            if label in ("strict", "recent"):
                if tag not in OLD:
                    out["cut"].append(
                        dict(**info, **integrity.prefix(x, p, "matched", b))
                    )
                for z in accounts.risk(g, verify=True):
                    out["risk"].append(dict(**info, **z))
        print("账户核对", label, len(plans), flush=True)
    return c.join(out)


def run(data, raw):
    inputs.check()
    return simulate(data, raw, catalog.read())
