"""只使用 2017–2023 开发区间。输出代表和完整搜索结果的摘要，不依赖线上任务。"""

from dataclasses import asdict
from itertools import product
from hashlib import sha256
import json
import numpy as np
from numba import njit
from .simulation import HERE, BASE, Policy, read, inputs, walk

# 年度/子段、各次冷启动相互重叠，权重表示偏好，不能按独立样本计算显著性。
WINDOWS = [
    (20170101, 20191231, 0.12),
    (20200101, 20211231, 0.19),
    (20220101, 20231231, 0.19),
    (20200101, 20231231, 0.30),
    (20170101, 20231231, 0.20),
]
EXITS_A = [(6, 0, 0), (5, 0, 0), (7, 0, 0), (6, 5, 0), (6, 0, 10)]
EXITS_B = [(4, 3, 0), (4, 3, 8), (4, 3, 12), (4, 4, 0), (5, 3, 0)]
RISKS = [(0, 0), (1, 12), (2, 12), (3, 6), (3, 10), (4, 12)]
DEVELOP = HERE / "development.json"


def grid():
    for ma, a, b, h1, h2, r in product(
        (0, 5), (0, -50, -100), (0, -25, -50), EXITS_A, EXITS_B, RISKS
    ):
        yield Policy(ma, a, b, *h1, *h2, *r)


def changes(p):
    return sum(
        (
            p.a_cap != 0,
            p.b_cap != 0,
            (p.a_hold, p.a_trail, p.a_profit) != EXITS_A[0],
            (p.b_hold, p.b_trail, p.b_profit) != EXITS_B[0],
            p.risk != 0,
        )
    )


@njit
def score(nav, dd, n, w, length):
    return 242.0 / length * np.log(nav) + 0.65 * ((w + 5) / (n + 10) - 0.5) - 0.8 * dd


@njit
def scan(days, legs, ma, quotes, vec, windows):
    result = np.empty((len(vec), len(windows), 2, 4))
    for i in range(len(vec)):
        for j in range(len(windows)):
            lo, hi = windows[j]
            for mode in range(2):
                nav, dd, n, w, _, _ = walk(
                    days, legs, ma, quotes, lo, hi, mode, vec[i], False
                )
                result[i, j, mode, 0] = score(nav, dd, n, w, hi - lo)
                result[i, j, mode, 1] = n
                result[i, j, mode, 2] = nav
                result[i, j, mode, 3] = dd
    return result


def summarize(d, policies):
    # 物理截断开发期之后的行情，避免误将复核期表现用于搜索。
    cutoff = d["days"].searchsorted(20240101)
    args = [x[:cutoff].copy() for x in inputs(d)]
    for i in range(max(0, cutoff - 48), cutoff):
        args[-1][i, cutoff - i + 5 :] = np.nan
    limits = np.array(
        [np.searchsorted(args[0], [start, end + 1]) for start, end, _ in WINDOWS]
    )
    weights = np.array([x[2] for x in WINDOWS])
    vec = np.stack([p.vector() for p in policies])
    out = scan(*args, vec, limits)
    lift = out[:, :, :, 0] - out[0, :, :, 0]
    main = lift[:, :, 0] @ weights
    stress = lift[:, :, 1] @ weights
    count = (out[:, :, :, 1] / np.maximum(1, out[0, :, :, 1])).min(axis=(1, 2))
    # 以分数改善的下限和轻量惩罚约束复杂度。单类最多一个代表。
    complexity = np.array([changes(p) for p in policies])
    objective = (
        0.60 * main + 0.30 * stress + 0.10 * lift.min(axis=(1, 2)) - 0.012 * complexity
    )
    reasons = (
        (main > 0)
        & (stress > 0)
        & (count >= 0.75)
        & (complexity <= 2)
        & (lift[:, 2, 0] >= -0.025)
    )
    # 至少两段独立时段的主估价改善，防止只押一次极端回撤。
    reasons &= (lift[:, :3, 0] > 1e-10).sum(axis=1) >= 2
    unique = set()
    chosen = {}
    for i in np.argsort(-objective, kind="stable"):
        p = policies[i]
        if not reasons[i] or objective[i] <= 0 or p in BASE.values():
            continue
        # 相对 v3 的开发区间收益增量，删除贡献最大的单个交易日后仍需为正。
        delta = []
        for z in (vec[i], vec[0]):
            nav = walk(*args, 0, cutoff, 0, z, True)[-1][:, 0]
            delta.append(np.diff(np.log(np.r_[1.0, nav])))
        diff = delta[0] - delta[1]
        if diff.sum() - diff.max() <= 0:
            continue
        group = (
            "risk" + str(p.risk)
            if p.risk
            else "discount"
            if p.a_cap or p.b_cap
            else "exit"
        ) + ("_ma" if p.ma else "_raw")
        if group in unique:
            continue
        unique.add(group)
        chosen[group] = dict(
            policy=asdict(p),
            score=round(float(objective[i]), 8),
            lift=round(float(main[i]), 8),
            stress=round(float(stress[i]), 8),
            min_count=round(float(count[i]), 8),
        )
    return dict(
        trials=len(policies),
        filter_pass=int(reasons.sum()),
        grid_sha256=sha256(
            np.round(np.column_stack([vec, out.reshape(len(vec), -1)]), 9).tobytes()
        ).hexdigest(),
        chosen=chosen,
    )


def check(target, body):
    if not target.is_file() or target.read_bytes() != body:
        raise ValueError(f"复核文件缺失或输出不符，未覆盖 {target.name}")


def shortlist():
    blob = json.loads(DEVELOP.read_text(encoding="utf-8"))
    return {
        **BASE,
        **{name: Policy(**v["policy"]) for name, v in blob["chosen"].items()},
    }


if __name__ == "__main__":
    res = summarize(read(), list(grid()))
    check(DEVELOP, (json.dumps(res, ensure_ascii=False, indent=2) + "\n").encode())
    print(res["trials"], res["filter_pass"], res["grid_sha256"])
    for k, v in res["chosen"].items():
        print(k, v["score"], Policy(**v["policy"]).vector())
