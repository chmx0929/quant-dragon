"""同步日历重抽的多重比较诊断。固定集合、居中日对数差、单侧检验，不做对全部历史研究的外推。"""

from __future__ import annotations

from hashlib import sha256

import numpy as np
from threadpoolctl import threadpool_limits

from . import (
    account as e,
)
from . import (
    catalog,
    inputs,
    local,
    resample,
    training,
)
from . import (
    common as c,
)
from .inputs import DIRECT, FIRST

DRAWS = 2048


def subset():
    chunks = []
    for label in local.FAMILIES:
        # 固定位置的分层抽样，不按当前回报选入。
        raw, shape = local.make(label)
        pick = np.linspace(0, len(raw) - 1, 4096, dtype=int)
        chunks.append(raw[pick])
        del raw
    return np.vstack(chunks)


def columns(data, A, b):
    chunk = 2400
    ret = np.empty((len(A), len(data.days) - data.lo(b)))
    for j in range(0, len(A), chunk):
        _, mat = e.many(data, A[j : j + chunk], b, trace=True)
        ret[j : j + len(mat)] = np.log1p(mat)
    return ret


def weight(n, w, b):
    paths = resample.blocks(n, w, b, DRAWS)
    d = np.arange(DRAWS)[:, None] * n
    counts = (
        np.bincount((d + paths).ravel(), minlength=DRAWS * n)
        .reshape(DRAWS, n)
        .astype(float)
    )
    assert np.all(counts.sum(axis=1) == n)
    return counts - 1.0


def evaluate(out, y, base, b, label):
    # 浮点特征碰撞只用来估算重复路径的程度，不用于删除检验对象。
    keys = set()
    for row in y:
        keys.add(sha256(np.rint(row * 1.0e10).astype(np.int64).tobytes()).digest())
    n = y.shape[1]
    values = y.sum(axis=1)
    top = values.argmax()
    # 相关矩阵的参与率。它是路径相似度摘要，不作为独立试验次数代入 p 值。
    cov = np.zeros((n, n))
    for j in range(0, len(y), 2048):
        q = y[j : j + 2048]
        u = q - q.mean(axis=1, keepdims=True)
        normalized = u / np.maximum(np.linalg.norm(u, axis=1, keepdims=True), 1.0e-11)
        cov += normalized.T @ normalized
    ratio = np.trace(cov) ** 2 / np.sum(cov * cov)
    for width in (10, 20, 40):
        counts = weight(n, width, b)
        best = np.full(DRAWS, -np.inf)
        for start in range(0, len(y), 2500):
            current = y[start : start + 2500] @ counts.T
            best = np.maximum(best, current.max(axis=0))
            del current
        for name, x in base.items():
            dif = values[top] - x.sum()
            # 均值不随重采样位置发生变化。对同一抽样先取候选最大值，再扣同一基线。
            h = best - counts @ x
            p = (1 + np.count_nonzero(h >= dif)) / (DRAWS + 1)
            out["test"].append(
                dict(
                    start=b,
                    group=label,
                    baseline=name,
                    count=len(y),
                    unique=len(keys),
                    participation=ratio,
                    max_pos=top,
                    log_peak=values[top],
                    difference=dif,
                    block=width,
                    trials=DRAWS,
                    null50=np.median(h),
                    null95=np.quantile(h, 0.95),
                    p=p,
                )
            )
        print("多重比较", b, label, width, flush=True)


def run(data):
    inputs.check()
    src = c.strict(data)
    out = c.collection()
    early, _, _ = training.library()
    sampled = subset()
    plans = {**c.base(src), **catalog.read()}
    with threadpool_limits(limits=6, user_api="blas"):
        for b in (FIRST, DIRECT):
            logs = {}
            for name, p in plans.items():
                v = c.simulate(src, name, p, b)[1].nav.values
                logs[name] = np.diff(np.log(np.r_[1.0, v]))
            base = {k: logs[k] for k in ("v4", "J", "L35", "L45_U", "C45")}
            fixed = np.array([logs[k] for k in catalog.read()])
            y = np.empty((len(early) + len(sampled) + len(fixed), fixed.shape[1]))
            n = len(early)
            y[:n] = columns(src, early, b)
            y[n : -len(fixed)] = columns(src, sampled, b)
            y[-len(fixed) :] = fixed
            evaluate(out, y[:n], base, b, "training")
            evaluate(out, y[n:], base, b, "sample")
            evaluate(out, y, base, b, "pooled")
    return c.join(out)
