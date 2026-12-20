"""分支方案的相同中断、漏单及完整机会重走。"""

import numpy as np

from . import common as c
from . import failure, inputs, pair, storage


def run(data, raw):
    inputs.check()
    src = c.strict(data)
    models = pair.read(src)
    all_models = {**c.base(src), **models}
    bag = c.collection()
    for b in (inputs.FIRST, inputs.DIRECT):
        for k, v in models.items():
            failure.delay(src, b, k, v, bag)
        failure.account(src, b, all_models, bag, raw, tuple(models), "misspair")
        failure.outage(src, b, all_models, bag)
    out = c.join(bag)
    z = out["pause"].query("method=='0'")
    single = storage.get("misspair", "singles")
    h = z.merge(single.rename(columns={"buy": "miss"}), on=["tag", "start", "miss"])
    assert len(h) == len(z)
    np.testing.assert_allclose(h.gain_x, h.gain_y, atol=1.0e-9, rtol=0)
    return out
