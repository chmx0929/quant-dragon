"""分支组合锁定后的同步漏买测试，含三次漏买和相连整轮。"""

import pandas as pd

from . import common as c
from . import inputs, omission, pair, storage


def run(data):
    inputs.check()
    src = c.strict(data)
    out = c.collection()
    models = {**c.base(src), **pair.read(src)}
    deals = pd.concat(
        [storage.get("performance", "deals"), pair.archived("deals")], ignore_index=True
    )
    for b in (inputs.FIRST, inputs.DIRECT):
        omission.groups(src, b, models, deals, out)
        for n in (1, 2, 3):
            omission.missing(src, b, models, out, n)
            print("追加共同漏单", b, n, flush=True)
    results = c.join(out)
    check = results["relative"]
    proof = storage.get("supplement", "double")
    for row in check[(check.baseline == "L45_U") & (check.degree == 2)].itertuples():
        v = proof[(proof.start == row.start) & (proof.tag == pair.TAGS[row.tag])].iloc[
            0
        ]
        assert abs(v.above - row.above) < 1.0e-10 and abs(v.gap - row.min_gap) < 1.0e-9
    return results
