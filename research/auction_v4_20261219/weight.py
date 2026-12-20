"""同均值、同波动、同尾部损失和同回撤是四个不同的事后实验，不能用于交易。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .config import STARTS, HERE, filehash
from .single import strategies
from .risk import adaptive, equalize, diagnostics, METRICS
from .balance import weighted
from .guarded import History
from .exposure import scale
from .challenge import canonical
from .cadence import conditions


PIN = "11e0d69b2efb436cbc06eaa98c2f931b9fdcbed5228e546715b3ca0ce9f0ac75"


def bundle(a, s):
    v = strategies(a, s)
    density = conditions(a)["top", 5]
    for base in ("v4", "hybrid"):
        _, rule, w = v[base]
        for name, z in (
            ("lean", 1 - 0.1 * density),
            ("shrink", np.where(density == 1, 0.75, 1.0)),
        ):
            f = scale(w * z)
            v[base + "_" + name] = weighted(a, f), rule, f
    return v


def evaluate():
    assert __debug__ and filehash(HERE / "WEIGHT_PLAN.md") == PIN
    calibration, controls = [], []
    for early in (False, True):
        a = History(early)
        for s in STARTS[-1:] if early else STARTS[:-1]:
            plans = bundle(a, s)
            for mode in ("matched", "open", "direct"):
                for target in ("v4", "hybrid"):
                    c, rule, _ = plans[target]
                    base = diagnostics(c.frame(s, rule, mode))
                    for tag in (
                        "v4",
                        "R25",
                        "D20half",
                        "hybrid",
                        "reserve",
                        "steady",
                        "fresh",
                        "v4_lean",
                        "hybrid_lean",
                        "v4_shrink",
                        "hybrid_shrink",
                    ):
                        if tag == target:
                            continue
                        b, r, w = plans[tag]
                        initial = b.frame(s, r, mode)
                        for kind in METRICS:
                            row = equalize(a, initial, w, r, s, mode, base, kind)
                            if row is not None:
                                calibration.append(
                                    dict(
                                        start=s,
                                        mode=mode,
                                        reference=target,
                                        tag=tag,
                                        metric=kind,
                                        prior=initial.nav.iloc[-1] - 1,
                                        benchmark=base["gain"],
                                        relative=(1 + row["gain"]) / (1 + base["gain"])
                                        - 1,
                                        **row,
                                    )
                                )
                controls.extend(
                    adaptive(
                        a,
                        s,
                        mode,
                        plans,
                        tags=("v4", "v4_lean", "R25", "hybrid", "hybrid_lean", "fresh"),
                    )
                )
    return {"calibrated": pd.DataFrame(calibration), "controls": pd.DataFrame(controls)}


if __name__ == "__main__":
    for name, data in evaluate().items():
        target = HERE / "challenge" / (name + ".csv")
        if canonical(data) != target.read_text(encoding="utf8"):
            raise ValueError(f"风险校验 {name} 不一致")
        print(name, len(data), "复算一致")
