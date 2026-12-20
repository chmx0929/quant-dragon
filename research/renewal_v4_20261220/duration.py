"""其余条件完全冻结，只变更一个单仓续持。分开领涨、突破、两者。"""

from itertools import product

import numpy as np

from research.rotation_v4_20261220 import credible

from . import decisions, inputs, screen
from . import rules as r


def levels(both=True):
    holding = list(product(range(1, 13), [-25, 0, 15, 30, 50]))
    market = list(product(range(1, 11), [-40, -20, -10, 0, 20]))
    if both:
        holding += [(0, 0)]
        market += [(0, 0)]
    # 条件全空等于无条件续，保留作对照。日增、一次分级等在只续一天时大部分重复。
    rules = [(1, 1, 20), (4, 1, 20)]
    for cap in (2, 3, 4, 6, 8):
        rules.append((1, cap, 20))
        rules.extend(
            (style, cap, step) for style in range(2, 10) for step in [10, 25, 40]
        )
    return holding, market, rules


def blocks():
    holding, market, rules = levels()
    for name, p in r.OFF.items():
        for scope in (2, 0, 1):
            for k in range(0, len(rules), 24):
                steps = rules[k : k + 24]
                arr = np.array(
                    [(*h, *m, *r) for r in steps for m in market for h in holding],
                    np.int32,
                )
                z = np.tile(r.vector(p), (len(arr), 1))
                z[:, 15] = scope
                z[:, [9, 11, 10, 12, 8, 13, 14]] = arr
                yield f"fast_{name}_{scope}_{k}", z
    for name, p in r.OFF.items():
        # 快侧只续一晚、原方式、不续，分别观察慢侧余份的作用。
        for cap in (0, 1, 4):
            z0 = r.vector(p.change(left=dict(extra=cap)))
            arr = np.array(
                [
                    (*h, *m, *u, scope)
                    for scope in (0, 2)
                    for u in rules
                    if u[1] in (1, 2, 4, 6) and u[2] in (20, 25)
                    for m in market[1::2]
                    for h in holding[1::2]
                ],
                np.int32,
            )
            z = np.tile(z0, (len(arr), 1))
            z[:, screen.S + np.array([9, 11, 10, 12, 8, 13, 14, 15])] = arr
            yield f"slow_{name}_{cap}", z
    for name, p in r.OFF.items():
        fixed = []
        for cap in range(9):
            for gate in (0, 1, 2, 3):
                h = 7 if gate % 2 else 0
                m = 5 if gate // 2 else 0
                fixed.append(
                    r.vector(
                        p.change(
                            left=dict(
                                extra=cap,
                                hold=h,
                                market=m,
                                h=p.left.h if h else 0,
                                m=-10 if m else 0,
                            )
                        )
                    )
                )
        yield "fixed_" + name, np.stack(fixed)


def run(data):
    inputs.check()
    return screen.analyze(
        decisions.prepare(credible.strict(data)), blocks(), keep=16, note=6
    )
