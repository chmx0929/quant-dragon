"""对追加组合做逐信号、逐项回放并分解两个分支各自的净影响。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from . import ablate, attribution, bridge, catalog, inputs, pair, storage
from . import common as c


def alternatives(src, models):
    options = pair.components()
    x = catalog.read()
    for tag, p in models.items():
        leader, br = options[tag]
        yield (
            tag,
            p,
            {
                "G": leader,
                "H": br,
                **{
                    h: x[h].change(
                        funds=leader.funds._asdict(),
                        left=dict(lead=60, br=40),
                        right=dict(lead=60, br=50),
                    )
                    for h in ("M40", "M45", "P45")
                },
            },
        )


def results(src, b, out, models):
    ss = pair.components()
    for tag, p, bench in alternatives(src, models):
        ablate.single(src, tag, p, b, out)
        leader, br = ss[tag]
        aa = dict(ablate.variants(leader))
        bb = dict(ablate.variants(br))
        assert set(aa) == set(bb)
        plans = {k: pair.combine(src, aa[k], bb[k]) for k in aa}
        plans.update(bench)
        for mode in ("matched", "joint_late", "fiveKnown", "hard", "onecent"):
            for k, q in plans.items():
                z = c.stats(src, tag, q, b, mode)
                out["ablate"].append(
                    dict(tag=tag, start=b, mode=mode, variant=k, **z.to_dict())
                )
    return out


def run(data):
    inputs.check()
    src = c.strict(data)
    models = pair.read(src)
    base = {**c.base(src), "C45": catalog.read()["C45"]}
    out = c.collection()
    deals = pd.concat(
        [storage.get("performance", "deals"), storage.get("confirm", "deals")]
    )
    miss = storage.get("misspair", "singles")
    for b, label in ((inputs.FIRST, "strict"), (inputs.DIRECT, "recent")):
        results(src, b, out, models)
        frame = deals[deals["sample"] == label]
        ids = np.flatnonzero(
            (src.days >= b) & (src.t.code >= 0) & (src.days < src.days[-1])
        ).astype(np.int32)
        rng = np.random.default_rng(attribution.SEED + b)
        right = np.stack([rng.permutation(ids) for _ in range(attribution.DRAWS // 2)])
        draws = np.concatenate([right, right[:, ::-1]])
        for tag, p, bench in alternatives(src, models):
            tests = {
                "renew": c.reprice(p, ablate.off),
                "stage": c.reprice(p, ablate.whole),
                "allocate": c.reprice(p, ablate.even),
                "brkH": bench["G"],
                "leadG": bench["H"],
            }
            for name, old in tests.items():
                attribution.changes(src, tag, p, b, name, old, draws, out)
                # 分支差必须落在该分支当日。另一个分支不能偷用未出现的参数。
                if name in ("brkH", "leadG"):
                    for row in out["signals"]:
                        if row["change"] == name and abs(row["marginal"]) > 1.0e-10:
                            assert src.t.leg[src.lo(row["signal"])] == int(
                                name == "brkH"
                            )
            for ref in ("v4", "L35", "L45_U"):
                bridge.deals(
                    src,
                    b,
                    tag,
                    p,
                    frame[frame.tag == tag],
                    ref,
                    frame[frame.tag == ref],
                    out,
                    miss,
                    base,
                )
            print("组合逐项", b, tag, flush=True)
    d = c.join(out)
    d["modules"] = attribution.modules(d["ablate"])
    return d
