"""分支组合完整对照，计价、独立账户、资金风险与成对日历块。"""

import numpy as np

from . import common as c
from . import inputs, pair, performance, pressure, resample, storage


def run(data, raw):
    inputs.check()
    src = c.strict(data)
    plans = pair.read(src)
    core = performance.simulate(data, raw, plans)
    out = {name: f[f.tag.isin(plans)] for name, f in core.items()}
    for label in ("annual", "summary", "carry", "nav"):
        before = pair.archived(label)
        after = out[label]
        keys = {
            "annual": ["tag", "sample", "year"],
            "summary": ["tag", "sample"],
            "carry": ["tag", "cut"],
            "nav": ["tag", "sample", "day"],
        }[label]
        before = before.sort_values(keys)
        if label != "carry":
            after = after[after["sample"].isin(["strict", "recent"])]
        after = after.sort_values(keys)
        assert before[keys].values.tolist() == after[keys].values.tolist()
        for col in ("gain", "dd", "win", "nav"):
            if col in before:
                np.testing.assert_allclose(
                    before[col], after[col], rtol=0, atol=1.0e-8, equal_nan=True
                )
    more = pressure.run(data, raw, plans)
    for k, v in more.items():
        out["stress_" + k] = v
    for k in ("evidence", "proof"):
        out[k] = pair.archived(k)
    for k, v in resample.run(data, plans).items():
        out[k] = v[v.tag.isin(plans)]
    z = out["stress_scenes"]
    baseline = storage.get("supplement", "methods")
    for row in baseline[
        (baseline.method == "actual") & (baseline.tag.isin(pair.TAGS.values()))
    ].itertuples():
        tag = next(k for k, v in pair.TAGS.items() if row.tag == v)
        q = z[
            (z.tag == tag) & (z.start == row.start) & (z.scenario == row.mode)
        ].gain.item()
        assert abs(q - row.gain) < 1.0e-8
    return out
