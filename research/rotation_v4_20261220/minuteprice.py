"""穿价条件不变，对第一根有效分钟报价给出另一组不利界限。"""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pandas as pd

from . import auctionproof, inputs, ledger, oracle, publication, storage
from . import engine as e


def prepared(data, raw):
    t = data.t
    ix = {s: i for i, s in enumerate(data.names)}
    depth = np.full((*t.depth.shape[:2], 10), -1, np.int32)
    assert t.depth.shape[-1] == 8
    depth[:, :, :8] = t.depth
    count = 0
    for key, v in raw.items():
        if v is None:
            continue
        sym, dt = key.split("_")
        i = data.lo(int(dt))
        c = ix[sym]
        row = t.bars[i, c]
        assert t.day[i] == int(dt)
        assert v[0, 0] in (930, 931) and row[1] == v[0, 1]
        assert 0 < row[3] <= v[0, 3] <= v[0, 1] <= v[0, 2] <= row[2]
        depth[i, c, 8:] = v[0, 2:4]
        count += 1
    assert count == 3971
    return replace(data, feed=data.feed._replace(t=t._replace(depth=depth)))


def run(data, raw):
    plans = auctionproof.policies(data)
    a = prepared(data, raw)
    checked = auctionproof.quotes(a)[1]
    rows = []
    proof = []
    counts = []
    entries = []
    controls = publication.combined("scenarios").set_index(["tag", "mode"])
    tests = storage.get("auctionproof", "summary")
    tests = tests[
        (tests.proof == "volume") & (tests["mode"] == "direct") & ~tests.reject_titles
    ].set_index("tag")
    for label, src in (
        ("archive", a),
        ("volume", checked["volume"]),
        ("none", checked["none"]),
    ):
        for k, p in plans.items():
            mode0 = "adverse" if label == "none" else "direct"
            check = e.run(src, p, mode=mode0)[0]
            expected = tests.loc[k] if label == "volume" else controls.loc[k, mode0]
            np.testing.assert_allclose(
                check.to_numpy(), expected[e.FIELDS].to_numpy(float), atol=1e-9
            )
            for mode in (
                ("first_only",) if label == "none" else ("first_equal", "first_minute")
            ):
                info = dict(tag=k, proof=label, mode=mode)
                stat, g, details = ledger.details(src, p, raw, mode=mode)
                rows.extend(ledger.annual(k, g, proof=label, mode=mode))
                verify = oracle.verify(src, p, raw, mode=mode)
                proof.append(dict(**info, **verify))
                orders = details["orders"]
                crossed = missing = equal = affected = 0
                for x in orders.itertuples():
                    if not x.px or (x.day >= inputs.DIRECT and label != "none"):
                        continue
                    buy = x.action == "buy"
                    bad = min(x.quote, x.high) if buy else max(x.quote, x.low)
                    if not (x.open < x.quote if buy else x.open > x.quote):
                        assert x.px == bad
                        continue
                    crossed += 1
                    v = raw.get(f"{x.symbol}_{x.day}")
                    missing += int(v is None)
                    single = v is not None and v[0, 2] == v[0, 3]
                    equal += int(single)
                    use = v is not None and (mode != "first_equal" or single)
                    px = bad
                    if use:
                        px = min(x.quote, v[0, 2]) if buy else max(x.quote, v[0, 3])
                    assert px == x.px and (px <= bad if buy else px >= bad)
                    affected += int(px != bad)
                    entries.append(
                        dict(
                            **info,
                            day=x.day,
                            symbol=x.symbol,
                            action=x.action,
                            wallet=x.wallet,
                            part=x.part,
                            open=x.open,
                            quote=x.quote,
                            minute=v[0, 0] if v is not None else 0,
                            ceiling=v[0, 2] if v is not None else 0,
                            floor=v[0, 3] if v is not None else 0,
                            used=use,
                            worst=bad,
                            px=px,
                        )
                    )
                counts.append(
                    dict(
                        **info,
                        crossed=crossed,
                        missing=missing,
                        equal=equal,
                        affected=affected,
                    )
                )
        print("开盘分钟", label, flush=True)
    return dict(
        annual=pd.DataFrame(rows),
        proof=pd.DataFrame(proof),
        counts=pd.DataFrame(counts),
        entries=pd.DataFrame(entries),
    )
