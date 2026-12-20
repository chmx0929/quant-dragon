"""全部主段首名对应的旧特征及各年边界都从历史前缀重新计算。原首名、原始同群仍依赖归档。"""

from __future__ import annotations

from time import monotonic

import numpy as np
import pandas as pd

from research.exit_v4_20261220 import sequence
from research.multi_v4_20261220 import tilts

from .inputs import FIRST


def run(data, env):
    prior = sequence.inputs(env)
    moments = prior["upstream"].copy()
    t = monotonic()
    for j, x in enumerate(moments.itertuples()):
        n = int(x.size)
        if not x.features:
            z = tilts.factors(env.a, False, n)
            pd.testing.assert_frame_equal(z, env.f.iloc[:n], check_exact=True)
            moments.loc[j, "features"] = len(z.columns)
        if (j + 1) % 25 == 0:
            print("原始分数截断", j + 1, round(monotonic() - t, 1), flush=True)
    selected = set(data.days[(data.t.code >= 0) & (data.days >= FIRST)])
    assert selected <= set(moments.cut) and moments.features.min() >= 70
    gap = prior["gaps"]
    history = []
    for i in np.flatnonzero((data.t.code >= 0) & (data.days >= FIRST)):
        for span in range(1, 21):
            expected = np.count_nonzero(data.t.code[i - span : i] >= 0)
            assert (data.feed.hist[i, span - 1] > 0) == (expected > 0)
            history.append(
                dict(
                    signal=data.days[i],
                    span=span,
                    start=data.days[i - span],
                    end=data.days[i - 1],
                    count=expected,
                )
            )
    return dict(upstream=moments, gaps=gap, history=pd.DataFrame(history))
