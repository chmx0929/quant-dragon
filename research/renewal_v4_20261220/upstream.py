"""注册制后的每一晚都用截断资料重算上游特征。检查新系统的续期市况在没有候选的日子也可见。"""

from time import monotonic

import numpy as np
import pandas as pd

from research.multi_v4_20261220 import tilts
from research.rotation_v4_20261220 import storage as previous
from research.rotation_v4_20261220 import suite

from . import decisions, inputs


def run(data, env):
    inputs.check()
    t = data.t
    tic = monotonic()
    src = decisions.prepare(data)
    out = []
    known = previous.get("upstream", "upstream")
    confirm = set(known.cut)
    for j in range(data.lo(), len(t.day)):
        end = j + 1
        # 重新生成所有持仓日及空仓日的现有派生特征。原始合格股票和风险名单仍依赖归档。
        cur = tilts.factors(env.a, False, end)
        pd.testing.assert_frame_equal(cur, env.f.iloc[:end], check_exact=True)
        feed = inputs.prior.short(data.feed, end)
        d = inputs.prior.construct(
            feed.t,
            data.names,
            cur.reset_index(drop=True),
            data.macro.iloc[:end],
            data.cut[:end],
        )
        new = decisions.prepare(d)
        for a, b in zip(new.feed[1:], src.feed[1:], strict=True):
            np.testing.assert_array_equal(a, b[:end])
        eligible = t.code[j] >= 0
        assert not eligible or int(t.day[j]) in confirm
        assert np.array_equal(
            new.feed.hist[-1] > 0, [any(t.code[j - n : j] >= 0) for n in range(1, 21)]
        )
        out.append(
            dict(
                day=t.day[j],
                length=end,
                features=len(cur.columns),
                signal=eligible,
                prior=int(t.day[j]) in confirm,
            )
        )
        if len(out) % 50 == 1:
            print(
                "截断日期", len(out), t.day[j], round(monotonic() - tic, 1), flush=True
            )
    return dict(
        upstream=pd.DataFrame(out),
        digest=suite.digest(data),
        expanded=suite.digest(src),
    )
