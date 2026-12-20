"""追加偏好分与前述主选完全分列。双漏买、滚动结果和分批增量不参加挑选。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from research.rotation_v4_20261220 import auctionproof

from . import (
    ablate,
    catalog,
    execution,
    inputs,
    integrity,
    ledger,
    omission,
    performance,
    rolling,
    secondary,
    storage,
)
from . import common as c


def selected(src):
    leaders = storage.get("secondary", "leaders")
    x = leaders[leaders["rank"] == 1]
    table = []
    choices = {}
    plans = catalog.read()
    for q in x.itertuples():
        label = "R" + str(int(q.row))
        table.append(dict(tag=label, model=q.group, row=int(q.row)))
        choices[label] = secondary.schedule(src, q, plans)
    return choices, pd.DataFrame(table)


def double(src, b, models, out):
    ref = c.base(src)["L45_U"]
    event = omission.rows(omission.cards(src, b), 2)
    base = omission.run_all(src, "L45_U", ref, event, b)
    for tag, p in models.items():
        x = omission.run_all(src, tag, p, event, b)
        delta = x[:, 0] - base[:, 0]
        i = delta.argmin()
        row = event[i, :, 0]
        out["double"].append(
            dict(
                tag=tag,
                start=b,
                cases=len(x),
                above=(delta > 1.0e-9).mean(),
                worst=x[:, 0].min(),
                low_sr=x[:, 4].min(),
                maxdd=x[:, 1].max(),
                gap=delta[i],
                own=x[i, 0],
                ref=base[i, 0],
                days=" ".join(map(str, src.days[row])),
            )
        )


def run(data, raw):
    inputs.check()
    src = c.strict(data)
    out = c.collection()
    models, labels = selected(src)
    quotes = auctionproof.quotes(data)[0]
    leaders = storage.get("secondary", "leaders")
    for b, name, _ in secondary.PERIODS:
        double(src, b, models, out)
        for tag, p in models.items():
            s, g, t = c.details(src, tag, p, raw, b)
            assert not s.switch_buys and not s.switched
            row = leaders[leaders.row == int(tag[1:])].iloc[0]
            assert abs(row[name + "_gain"] - s.gain) < 1.0e-8
            info = dict(tag=tag, sample=("strict" if b == inputs.FIRST else "recent"))
            out["summary"].append(performance.note(s, g, **info))
            out["account"].append(dict(**info, **c.verify(src, tag, p, raw, b)))
            out["cut"].append(dict(**info, **integrity.prefix(src, p, "matched", b)))
            out["annual"].extend(ledger.annual(tag, g, sample=info["sample"]))
            for tab in ("deals", "nav", "states", "orders", "triggers", "plans"):
                out[tab].append(t[tab].assign(**info))
            proof, q, _ = execution.proof(src, raw, quotes, g, t)
            out["proof"].append(dict(**info, **proof))
            out["evidence"].append(q.assign(**info))
            if b == inputs.FIRST:
                performance.continuous(out, tag, g)
            rolling.windows(src, tag, p, b, out)
            alt = {
                "actual": p,
                "even": c.reprice(p, ablate.even),
                "no_renew": c.reprice(p, ablate.off),
                "whole": c.reprice(p, ablate.whole),
                "half": c.reprice(p, lambda t: t.change(right=dict(share=50))),
            }
            for mode in (
                "matched",
                "joint_late",
                "hard",
                "onecent",
                "fiveKnown",
                "late",
                "strictOpen",
            ):
                if mode == "strictOpen" and b != inputs.DIRECT:
                    continue
                for k, chosen in alt.items():
                    st = c.stats(src, tag, chosen, b, mode)
                    if k == "actual" and mode in ("joint_late", "hard"):
                        assert (
                            abs(
                                st.gain
                                - row[
                                    name
                                    + (
                                        "_late_gain"
                                        if mode == "joint_late"
                                        else "_hard_gain"
                                    )
                                ]
                            )
                            < 1.0e-8
                        )
                    out["methods"].append(
                        dict(tag=tag, start=b, mode=mode, method=k, **st.to_dict())
                    )
            cases = omission.rows(omission.cards(src, b), 1)
            x = omission.run_all(src, tag, p, cases, b)
            ref = storage.get("omission", "singles")
            ref = ref[(ref.tag == "L45_U") & (ref.start == b)].sort_values("buy")
            np.testing.assert_array_equal(ref.buy, src.days[cases[:, 0, 0]])
            np.testing.assert_allclose(
                [x[:, 0].min(), (x[:, 0] - ref.gain.to_numpy()).min(), x[:, 1].max()],
                [row[name + i] for i in ("_min_gain", "_min_gap", "_max_dd")],
                rtol=0,
                atol=1.0e-8,
            )
            out["singles"].append(
                pd.DataFrame(x, columns=omission.FIELDS).assign(
                    tag=tag, start=b, buy=src.days[cases[:, 0, 0]]
                )
            )
            for k, end, start in [
                ("past", 20230101, 20170101),
                ("before", inputs.DIRECT, inputs.FIRST),
                ("year26", None, 20260101),
            ]:
                if b != inputs.FIRST:
                    continue
                stat = c.stats(src, tag, p, start, end=end)
                out["outside"].append(dict(tag=tag, sample=k, **stat.to_dict()))
    res = c.join(out)
    older = storage.get("rolling", "paths")
    full = rolling.relative(
        pd.concat(
            [older[older.tag.isin([*inputs.OLD, "C45"])], res["paths"]],
            ignore_index=True,
        )
    )
    res["relative"] = full[full.tag.isin(models)]
    res["selected"] = labels
    res["policies"] = catalog.pack(models)
    return res
