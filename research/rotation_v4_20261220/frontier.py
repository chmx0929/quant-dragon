"""把已经报告的主段高点放回同一套逐笔和压力流程。不能用作样本外高点。"""

from __future__ import annotations

from collections import defaultdict

import numpy as np
import pandas as pd

from research.exit_v4_20261220 import accounts

from . import catalog, confirm, evidence, ledger, oracle, storage, stress
from . import rules as r


def run(data, raw):
    models = {
        "MaxGain": confirm.recover("weight", 24927),
        "MaxScore": confirm.recover("weight", 24925),
        "MaxSR": catalog.from_archive(("W_sr",))["W_sr"],
    }
    peaks = storage.get("correction", "peaks")
    peak = peaks.loc[peaks.groupby("how").value.idxmax()].set_index("how")
    records = defaultdict(list)
    annual = []
    activity = []
    tests = []
    daily = []
    risk = []
    for k, method in zip(models, ("gain", "main", "sr"), strict=True):
        p = models[k]
        for mode in ("matched", "joint_late"):
            s, g, d = ledger.details(data, p, raw, mode=mode)
            if mode == "matched":
                np.testing.assert_allclose(
                    s, peak.loc[method, s.index].to_numpy(dtype=float), atol=1e-9
                )
                annual += ledger.annual(k, g)
            for name, v in dict(**d, switches=evidence.swaps(data, g, d)).items():
                if len(v):
                    records[name].append(v.assign(tag=k, mode=mode))
            tests.append(
                dict(tag=k, mode=mode, **oracle.verify(data, p, raw, mode=mode))
            )
            activity.append(dict(tag=k, mode=mode, **evidence.activity(g, d)))
            daily.append(dict(tag=k, mode=mode, **ledger.intraday(data, raw, g, d)))
            risk.extend(
                dict(tag=k, mode=mode, **v) for v in accounts.risk(g, verify=True)
            )
    return dict(
        **{k: pd.concat(items, ignore_index=True) for k, items in records.items()},
        annual=pd.DataFrame(annual),
        scenarios=stress.run_modes(data, models),
        policy=pd.DataFrame([row for k, v in models.items() for row in r.encode(k, v)]),
        proof=pd.DataFrame(tests),
        activity=pd.DataFrame(activity),
        intraday=pd.DataFrame(daily),
        risk=pd.DataFrame(risk),
        omit=stress.omit(data, models),
    )
