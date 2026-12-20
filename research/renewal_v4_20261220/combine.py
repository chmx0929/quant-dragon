"""把同一决策的整组参数放回组合，不假定各个高点可以相加。"""

from __future__ import annotations

import numpy as np
from scipy.stats import qmc

from research.rotation_v4_20261220 import credible

from . import components, decisions, inputs, screen
from . import rules as r

S = screen.S
W = screen.W
BASE = r.vector(r.C45)
BIDS = [1, 2, S + 1, S + 2]
ASKS = [6, 7, S + 6, S + 7]
LIFE = [3, 4, 5, S + 3, S + 4, S + 5]
SPLIT = [S + 19, S + 20, S + 21, S + 22, S + 23]
HOLD = [8, 9, 10, 11, 12, 13, 14, 15, 28]
MONEY = list(range(W, W + 7))
GUARD = [16, 17, 18, 24]
CONDITIONAL = [26, 27, S + 26, S + 27]
SIZES = [0, 25, S, S + 25]
SEED = 405881
GROUPS = ("hybrid", "plain", "own", "mixed", "smooth", "late", "long")
DRAWS = 19
BLOCK = 15


def unique(a):
    x = np.asarray(a, np.int32)
    return x[np.sort(np.unique(x, axis=0, return_index=True)[1])]


def sample(src, cols, k, fields, count=18):
    a = [BASE[None, cols]]
    for f in fields:
        best = screen.top(src, f, count, k)[r.COLUMNS].to_numpy(np.int32)
        a.append(unique(best[:, cols]))
    return unique(np.concatenate(a))


def arrays():
    h = screen.read("duration")
    sets = screen.read("components")
    fields = ["score", "stable", "efficiency", "reg", "auc_gain", "reg_gain"]
    vals = {}
    for k, cols in [
        ("bids", BIDS),
        ("asks", ASKS),
        ("life", LIFE),
        ("stages", SPLIT),
        ("sizes", SIZES),
        ("money", MONEY),
        ("flow", MONEY),
        ("cond", CONDITIONAL),
        ("guard0", GUARD),
        ("guard1", [S + j for j in GUARD]),
    ]:
        vals[k] = sample(sets, cols, k, fields, 42)
    vals["fast"] = sample(h, HOLD, "fast_", fields + ["simple"], 56)
    cols = [j + S for j in HOLD]
    vals["slow"] = sample(h, cols, "slow_", fields, 20)
    return vals


def create(u, kind, vs, base):
    x = np.tile(BASE, (len(u), 1))

    def block(k, ids, values):
        table = np.asarray(values)
        x[:, ids] = table[(u[:, k] * len(table)).astype(int)]

    def part(key, frac=0.3):
        a = vs[key]
        return np.concatenate([np.repeat(a[:1], max(1, int(len(a) * frac)), axis=0), a])

    def combine(*values):
        return unique(np.vstack(values))

    plain = kind in ("plain", "smooth", "own", "late")
    hard = kind in ("hybrid", "mixed", "long")
    if hard:
        block(0, HOLD, part("fast", 0.025))
    else:
        block(0, HOLD, base[:6, HOLD])
    block(1, BIDS, part("bids", 0.18))
    block(2, ASKS, part("asks", 0.28))
    if hard:
        block(3, LIFE, part("life", 0.45))
        block(4, SPLIT, part("stages", 0.2))
    else:
        block(
            3,
            LIFE,
            [
                [4, 3, 2, 7, 4, 2],
                [4, 3, 2, 7, 4, 2],
                [4, 3, 2, 7, 4, 2],
                [4, 3, 2, 7, 5, 2],
                [4, 4, 2, 7, 4, 2],
                [4, 3, 2, 7, 4, 3],
                [4, 3, 2, 8, 4, 2],
                [5, 3, 2, 7, 4, 2],
            ],
        )
        block(4, S + 19, [33, 50, 50, 50, 60, 67, 75, 80])
    if kind == "own":
        block(5, S + 23, [2, 3, 4, 5, 6])
        block(6, S + 20, [4, 5, 6, 6])
        block(7, [S + 21, S + 22], [[5, 3], [5, 3], [4, 2], [6, 3], [6, 4]])
    if kind == "late":
        # 将是否有新候选完全从首份条件中移出，保留弱势尾仓先结束的可能。
        block(5, S + 23, [2, 3, 5, 6])
        block(6, S + 20, [4, 5, 6, 7, 9, 10])
        block(
            7,
            [S + 21, S + 22],
            [[4, 2], [4, 3], [5, 3], [5, 3], [6, 2], [6, 3], [6, 4]],
        )
    if kind == "long":
        block(5, [S + j for j in HOLD], vs["slow"][1:])
    if hard:
        block(8, SIZES, part("sizes", 0.6))
        block(9, GUARD, part("guard0", 1.5))
        block(10, [S + j for j in GUARD], part("guard1", 2.0))
        block(11, CONDITIONAL, part("cond", 1.0))
    if kind in ("mixed", "long"):
        block(12, MONEY, combine(part("money"), part("flow")))
    elif kind == "hybrid":
        block(12, MONEY, part("money", 0.2))
    else:
        block(12, W, [5, 8, 10, 10, 10, 12, 15, 18, 20, 21, 22])
        block(
            13,
            W + 1,
            [20, 25, 30, 35] if kind == "smooth" else [25, 35, 40, 45, 45, 45],
        )
        block(
            14,
            W + 2,
            [20, 30, 40, 50, 60, 80]
            if kind == "smooth"
            else [0, 10, 20, 30, 40, 40, 50, 60],
        )
        block(15, W + 5, [40, 45, 50, 50, 50, 55, 60])
    # 不把期限已不允许的提前日期当作额外自由度
    x[:, S + 20] = np.minimum(x[:, S + 20], x[:, S + 3] - 1)
    x[:, S + 21] = np.minimum(x[:, S + 21], x[:, S + 3] - 1)
    x[:, S + 22] = np.minimum(x[:, S + 22], x[:, S + 21] - 1)
    assert plain != hard
    return x


def blocks(d=DRAWS, b=BLOCK):
    vs = arrays()
    anchors = components.anchors()
    base = np.array(
        [r.vector(anchors[k]) for k in ("D", "D6", "Dr", "Dq", "Train", "C45")]
    )
    for j, label in enumerate(GROUPS):
        sequence = qmc.Sobol(16, seed=SEED + j)
        for i in range(2 ** (d - b)):
            yield f"{label}_{i:02}", create(sequence.random(2**b), label, vs, base)


def run(data):
    inputs.check()
    src = decisions.prepare(credible.strict(data))
    return screen.analyze(src, blocks(), keep=18, note=8)
