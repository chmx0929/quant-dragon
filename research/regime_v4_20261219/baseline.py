"""用冻结的 v4 逐日回放核对重新生成的信号及估价。"""

import numpy as np
from tests.release import simulation, search
from .inputs import load
from .engine import simulate, metrics
from .policies import core


def check(early):
    x = load(early)
    original = simulation.read(early)
    p = core(x)
    for start in (
        [20110101] if early else [20170101, 20200101, 20220101, 20240101, 20250116]
    ):
        for mode in simulation.MODES:
            reference = simulation.replay(
                original, search.shortlist()["risk1_ma"], start, mode=mode
            )
            f = simulate(x, p, start, mode=mode)
            assert np.array_equal(f.index, reference.index)
            np.testing.assert_allclose(
                f[reference.columns].to_numpy(),
                reference.to_numpy(),
                atol=2e-10,
                rtol=0,
            )
            if mode in ("matched", "direct_only"):
                d = metrics(f)
                print(
                    start,
                    mode,
                    d["n"],
                    d["w"],
                    round(d["gain"] * 100, 2),
                    round(d["dd"] * 100, 2),
                    flush=True,
                )
    print("每日逐列一致", early, flush=True)


if __name__ == "__main__":
    check(False)
    check(True)
