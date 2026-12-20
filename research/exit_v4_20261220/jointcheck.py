"""在新分批标签上重新执行旧检验。原有证据不变，额外七个证券日单独核验。"""

import json
from collections import defaultdict
from hashlib import sha256

import numpy as np
import pandas as pd

from research.multi_v4_20261220 import metrics

from . import (
    challenge,
    combined,
    diagnosis,
    impact,
    inference,
    joint,
    local_extra,
    partial,
    source,
    stress,
    triple,
)
from . import design as d
from . import engine as e
from . import shocks as sh

SHA = "8e51ac18c1fc709d6c305cf598bb884210079ed75149f0c356523bc2f56741ad"


def prices(env, tags):
    a, quotes, _, masks = source.verify(env)
    extra = local_extra.FILE.read_bytes().replace(b"\r\n", b"\n")
    assert sha256(extra).hexdigest() == SHA
    ids = {name: i for i, name in enumerate(env.a.names)}
    old = combined.gather("orders", tags)
    keys = ["day", "symbol"]
    index = (
        old[keys + ["ref", "open", "high", "low", "upper", "floor"]]
        .drop_duplicates()
        .set_index(keys, verify_integrity=True)
    )
    rows = index.index.difference(quotes.set_index(keys).index)
    assert len(rows) == 7
    for day, sym, halt, bounds, ohlc, factor in json.loads(extra):
        assert (day, sym) in rows and not halt and not ohlc and bounds
        row = env.t.bars[env.t.day.searchsorted(day), ids[sym]]
        np.testing.assert_array_equal(
            row[[0, 1, 2, 3, 5, 6]], index.loc[(day, sym)].values
        )
        np.testing.assert_array_equal(row[5:7], bounds)
        np.testing.assert_allclose(row[7], factor, atol=1e-8, rtol=1e-8)
        assert (
            row[14] == 0
            and abs(row[0] * 1.1 - row[5]) <= 0.50001
            and abs(row[0] * 0.9 - row[6]) <= 0.50001
        )
    checks = []
    marks = old[old.opening & old.px.gt(0)].drop_duplicates(keys)
    data = {(v[0], v[1]): v[2] for v in source.load()["auction"]}
    for r in marks.itertuples():
        assert abs(r.open * 0.01 - data[(r.day, r.symbol)]) < 0.0051
        assert (r.day >= 20250116) == r.direct
        i = env.t.day.searchsorted(r.day)
        checks.append(
            dict(
                day=r.day,
                symbol=r.symbol,
                direct=r.direct,
                matched=masks["volume"][i, ids[r.symbol]],
                flat=masks["flat"][i, ids[r.symbol]],
            )
        )
    veto = a.buy[(a.case + a.review + a.unlock + a.hits) > 0].to_numpy()
    assert len(veto) == 15
    rows = []
    for est in ("archive", "none", "volume", "flat"):
        other = env if est == "archive" else source.narrow(env, masks[est])
        for scope in ("clean", "wide"):
            dates = veto if scope == "wide" else veto[:0]
            event = e.blank(other.t)
            event[other.t.day.searchsorted(dates), 0] = -1
            for mode in (
                ("matched", "direct", "joint", "late")
                if est == "archive"
                else ("matched", "fiveKnown")
            ):
                for tag in tags:
                    g = other.view(tag, mode=mode, ev=event)
                    assert not g.loc[dates, "bought"].any()
                    if not len(dates) and est == "archive" and mode == "matched":
                        np.testing.assert_allclose(
                            g.nav.iloc[-1] - 1,
                            combined.overview().at[tag, "gain"],
                            atol=1e-9,
                        )
                    for entry in metrics.years(g):
                        rows.append(
                            dict(
                                tag=tag,
                                scope=scope,
                                source=est,
                                mode=mode,
                                veto=len(dates),
                                **entry,
                            )
                        )
    return dict(quote=pd.DataFrame(checks), source=pd.DataFrame(rows))


def run(env):
    book = joint.attach(env)
    targets = (*inference.BASES, "Q_KK_even", "Q_GK_even", *book)
    data, packed = stress.test(env, targets, combined)
    data["random_pairs"] = data.pop("relative")
    hist = defaultdict(list)
    for mode in inference.SCENES:
        paths, annual = inference.paths(env, targets, mode, combined, data["scenes"])
        inference.sample(paths, mode, hist)
        hist["annual"].extend(annual)
    data.update({k: pd.DataFrame(v) for k, v in hist.items()})
    jobs = sh.Tests(env, tuple(book))
    other = (*d.OLD, "Q_KK_even", "Q_GK_even", *book)
    ledger = combined.split("deals", other)
    data["drop"] = impact.focus(jobs, ledger)
    data["common"] = challenge.shared(sh.Tests(env, other), ledger)
    data.update(impact.timing(jobs))
    data.update(impact.blocks(jobs, combined))
    data.update(diagnosis.distribution(env, book, combined))
    data["paired"] = diagnosis.pairs(env, jobs)
    rows = []
    for tag, p in book.items():
        control = {mode: env.pair(tag, mode=mode) for mode in ("matched", "joint")}
        for mode, trial, part in partial.TRIALS:
            result = partial.one(env, p, mode, trial, part, control[mode])[0]
            rows.append(dict(tag=tag, **result))
    data["fractional"] = pd.DataFrame(rows)
    print("错单与分份成交检查完成", flush=True)
    data.update(prices(env, tuple(book)))
    partial.restored(env)
    test, _ = triple.test(env, (*triple.REFERENCES, *book))
    data.update({"triple_" + k: v for k, v in test.items()})
    return data, {
        *packed,
        "random_pairs",
        "annual",
        "interval",
        "omit",
        "source",
        "common",
        "each",
        "single_shift",
        "drop",
        "age_hist",
    }
