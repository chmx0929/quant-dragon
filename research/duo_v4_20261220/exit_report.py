"""独立卖点搜索后冻结，检验真实现金、逐日截断、共同漏单和相同风险。"""

from __future__ import annotations

import numpy as np
import pandas as pd
from numba import njit, prange

from research.multi_v4_20261220 import metrics, reserve, timing
from research.multi_v4_20261220.rules import SCENES

from . import basis as b
from . import catalog as cat
from . import exit_audit, exit_select, failures, risk, suite, traces
from . import exit_book as eb
from . import portfolio as po

WATCH = (
    "exit_robust",
    "exit_different",
    "exit_peak_sr",
    "exit_peak_gain",
    "exit_standard",
    "exit_avoid",
    "exit_no_six",
    "exit_old",
    "roll_robust",
    "known_robust",
    "roll_peak_sr",
    "roll_peak_gain",
    "roll_standard",
)


@njit(cache=True, parallel=True)
def test(t, book, left_id, r, w, tr, start, mode, events):
    z = np.empty((len(events), 7))
    for i in prange(len(events)):
        x, y = eb.linked(t, book, left_id, r, start, len(t.day), mode, events[i], tr)
        v = po.assemble(x, y, w[start:], True, False)[1]
        for j, k in enumerate((0, 1, 5, 6, 7, 3, 2)):
            z[i, j] = v[k]
    return z


def missing(a, book, pairs, tr, deal):
    t = a.tape
    start = t.day.searchsorted(b.G)
    rows = []
    losses = []
    for kind, events, days in failures.opportunity(t, "matched"):
        if kind not in ("buy", "two", "miss5", "block5"):
            continue
        for tag in WATCH:
            v = test(t, book, *eb.parameters(t, pairs[tag]), tr, start, 0, events)
            worst = int(v[:, 1].argmax())
            rows.append(
                dict(
                    first=t.day[days[worst, 0]] if days[worst, 0] else 0,
                    second=t.day[days[worst, 1]] if days[worst, 1] else 0,
                    **failures.quant(tag, "matched", kind, v),
                )
            )
            if kind in ("two", "miss5"):
                path, e, _ = exit_audit.check(
                    a, book, pairs[tag], tr, b.G, "matched", events[worst]
                )
                x = metrics.measure(path)
                np.testing.assert_allclose(
                    v[worst], [x[k] for k in failures.FIELDS], atol=1e-9
                )
    w_trades = suite.table("deals", "accounts").query("tag=='W'")
    for tag in WATCH:
        own = deal[deal.tag == tag]
        for n in (1, 2, 3, 5):
            for source, days in (
                ("self", own.nlargest(n, "log").buy),
                ("W", w_trades.nlargest(n, "log").buy),
            ):
                shock = np.zeros((len(t.day), 2), np.int8)
                shock[t.day.searchsorted(days), 0] = -1
                g, *_ = eb.view(t, book, pairs[tag], tr, event=shock)
                losses.append(
                    dict(
                        tag=tag,
                        n_drop=n,
                        reference=source,
                        dates=" ".join(map(str, days)),
                        **metrics.measure(g),
                    )
                )
    return dict(exit_fail=pd.DataFrame(rows), exit_remove=pd.DataFrame(losses))


def checks(a, book, pairs, tr):
    t = a.tape
    start = t.day.searchsorted(b.G)
    records = []
    for tag in WATCH:
        left_id, r, w = eb.parameters(t, pairs[tag])
        shock = np.zeros((len(t.day), 2), np.int8)
        for mode in (0, 10):
            x, y = eb.linked(t, book, left_id, r, start, len(t.day), mode, shock, tr)
            path = po.assemble(x, y, w[start:], True)[0]
            for stop in range(start + 1, len(t.day) + 1):
                u = timing.short(t, stop)
                v, z = eb.linked(
                    u,
                    book,
                    left_id[:stop],
                    r[:stop],
                    start,
                    stop,
                    mode,
                    shock[:stop],
                    tr[:stop],
                )
                assert np.array_equal(x[: len(v)], v) and np.array_equal(y[: len(z)], z)
                current = po.assemble(v, z, w[start:stop], True)[0]
                assert np.array_equal(current, path[: len(current)])
            records.append(
                dict(tag=tag, mode=SCENES[mode], prefixes=len(x), max_error=0.0)
            )
    return pd.DataFrame(records)


def run(a, f, q, opts):
    q, opts = cat.extend(q, opts, f)
    output = exit_select.search(a, q)
    book = eb.grid(q)
    t = a.tape
    tr = eb.amplitude(t)
    pairs = exit_select.chosen(output["exit_choices"])
    annual = []
    pnl = []
    terms = []
    pressure = []
    validation = []
    details = []
    for tag, settings in pairs.items():
        for day, (i, j, w) in sorted(settings.items()):
            terms.append(
                dict(
                    tag=tag,
                    effective=day,
                    left=i,
                    right=j,
                    share=w,
                    **{
                        side + "_" + key: v
                        for side, n in (("left", i), ("right", j))
                        for key, v in zip(
                            ("risk", "method", "trigger", "m"), eb.META[n], strict=True
                        )
                    },
                )
            )
        for origin in (b.G, b.MAIN, b.R):
            if origin < b.G and min(settings) > 0:
                continue
            modes = (
                SCENES
                if origin == b.G and tag in WATCH
                else exit_select.MODES
                if origin == b.G
                else ("matched", "direct")
            )
            for mode in modes:
                g, z, x, y = eb.view(t, book, settings, tr, origin, mode)
                rows = metrics.years(g)
                annual.extend(
                    dict(tag=tag, origin=origin, mode=mode, **row) for row in rows
                )
                np.testing.assert_allclose(
                    z, [rows[0][k] for k in po.FIELDS], atol=1e-10
                )
                if origin == b.G and mode in ("matched", "joint"):
                    path, e, d = exit_audit.check(a, book, settings, tr, origin, mode)
                    validation.append(
                        dict(tag=tag, mode=mode, days=len(path), max_error=e.gap)
                    )
                    if mode == "matched":
                        pnl.append(d["deals"].assign(tag=tag))
                        details.append(dict(tag=tag, **traces.stats(a, g, d, e)))
                    for method in ("sameVol", "sameGross", "prior"):
                        if method == "prior":
                            result = reserve.intervals(g, 0.15, 242)
                        else:
                            _, result = risk.scale(
                                g,
                                "vol" if method == "sameVol" else "gross",
                                0.15 if method == "sameVol" else 0.14,
                            )
                        pressure.append(
                            dict(
                                tag=tag,
                                mode=mode,
                                method=method,
                                **metrics.measure(risk.rewrite(g, result)),
                            )
                        )
    output.update(
        exit_annual=pd.DataFrame(annual),
        exit_policy=pd.DataFrame(terms),
        exit_diagnostics=pd.DataFrame(details),
        exit_checks=pd.DataFrame(validation),
        exit_equal=pd.DataFrame(pressure),
        exit_deals=pd.concat(pnl, ignore_index=True),
    )
    print("对动态卖出逐日截断、拒买和复算。", flush=True)
    output["exit_prefix"] = checks(a, book, pairs, tr)
    output.update(missing(a, book, pairs, tr, output["exit_deals"]))
    return output, set()
