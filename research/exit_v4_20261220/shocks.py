"""统一故障评估。旧单仓、旧带补充仓及新双单仓均从相同交易日历重新生成委托。"""

from __future__ import annotations

import numpy as np
import pandas as pd
from numba import njit, prange

from research.duo_v4_20261220 import portfolio as po
from research.multi_v4_20261220 import metrics

from . import design as d
from . import engine as e
from . import legacy

FIELDS = "gain dd win n sharpe vol mean_gross".split()
COLUMNS = {k: i for i, k in enumerate(FIELDS)}
SEED = 2026122027


@njit(cache=True, parallel=True)
def loops(t, left, right, index, w, lo, mode, lag, aa, bb, tr):
    out = np.empty((len(aa), 7))
    for i in prange(len(aa)):
        x, y = e.linked(
            t, left, right, index, lo, len(t.day), mode, lag, aa[i], bb[i], tr
        )
        _, v = po.assemble(x, y, w[lo:], True, False)
        for j, k in enumerate((0, 1, 2, 3, 6, 5, 7)):
            out[i, j] = v[k]
    return out


class Tests:
    def __init__(self, env, tags):
        self.env = env
        self.t = env.t
        self.lo = self.t.day.searchsorted(d.b.G)
        self.signals = np.flatnonzero(
            (self.t.code >= 0) & (self.t.day >= d.b.G) & (self.t.day < self.t.day[-1])
        )
        self.buys = self.signals + 1
        self.spec = {
            k: d.clocks(self.t, env.policy[k]) for k in tags if k in env.policy
        }
        self.tags = tags
        self.n = len(self.t.day)
        self.fresh = np.zeros((self.n, 4), np.int32)

    def many(self, tag, a, b=None, mode="matched"):
        if b is None:
            b = a
        assert a.shape == b.shape and a.shape[1:] == self.fresh.shape
        if tag in self.spec:
            return loops(
                self.t, *self.spec[tag], self.lo, *d.scene(mode), a, b, self.env.tr
            )
        assert tag in d.OLD[:4] and mode != "joint_late"
        return legacy.batch(self.env, tag, self.lo, mode, a, b)

    def restate(self, tag, event, mode="matched"):
        actual = self.env.view(tag, d.b.G, mode, event)
        return np.array([metrics.measure(actual)[k] for k in FIELDS])

    def compare(self, tag, mode, ev, result):
        ref = self.restate(tag, ev, mode)
        if not np.isfinite(ref[2]) and result[3] == 0:
            ref[2] = 0.0
        if not np.isfinite(ref[4]) and result[5] < 1.0e-11:
            ref[4] = 0.0
        np.testing.assert_allclose(result, ref, rtol=1.0e-9, atol=1.0e-9)

    def empty(self, n):
        return np.zeros((n, self.n, 4), np.int32)


def rows(raw):
    return pd.DataFrame(raw, columns=FIELDS)


def envelope(values):
    out = dict(size=len(values))
    for j, k in enumerate(FIELDS):
        data = values[:, j]
        q = np.quantile(data, (0.0, 0.05, 0.25, 0.5, 0.75, 0.95, 1.0))
        out.update(
            {
                k + "_" + name: val
                for name, val in zip(
                    ("min", "p05", "q1", "median", "q3", "p95", "max"), q, strict=True
                )
            }
        )
    return out


def random_events(n, shape, style, seed, lo=0):
    """随机种子公开且不随账户变化。故障仅改变当晨能否执行，不能回写此前的意向单。"""
    rng = np.random.default_rng(seed)
    e = np.zeros((n, shape, 4), np.int32)
    m = shape - lo
    if style == "morning":
        e[:, lo:, 0] = -(rng.random((n, m)) < 0.10).astype(np.int32)
    elif style == "sell":
        e[:, lo:, 1] = -(rng.random((n, m)) < 0.10).astype(np.int32)
    elif style == "both":
        e[:, lo:, :2] = -(rng.random((n, m, 1)) < 0.10).astype(np.int32)
    elif style == "sporadic":
        e[:, lo:, :2] = -(rng.random((n, m, 2)) < 0.05).astype(np.int32)
    elif style == "cluster":
        first = rng.random((n, m)) < 0.02
        fail = first.copy()
        for k in range(1, 5):
            fail[:, k:] |= first[:, :-k]
        e[:, lo:, :2] = -fail[:, :, None].astype(np.int32)
    else:
        raise ValueError(style)
    return e


def monte(jobs, tags, iterations=2048):
    """日期共同故障留逐次统计用于配对差，独立故障只用于两条委托线路。"""
    group = []
    delta = []
    for s, (key, mode, solo) in enumerate(
        (
            ("morning", "matched", False),
            ("sell", "matched", False),
            ("both", "matched", False),
            ("cluster", "matched", False),
            ("sporadic", "matched", False),
            ("both", "matched", True),
            ("both", "joint", False),
        )
    ):
        label = "separate" if solo else key
        current = [k for k in tags if not (solo and k in d.OLD[:3])]
        all_results = {tag: [] for tag in current}
        for start in range(0, iterations, 256):
            n = min(256, iterations - start)
            base = SEED + s * 100000 + start
            a = random_events(n, jobs.n, key, base, jobs.lo)
            b = random_events(n, jobs.n, key, base + 1, jobs.lo) if solo else a
            for tag in current:
                results = jobs.many(tag, a, b, mode)
                all_results[tag].append(results)
                if start == 0 and not solo and mode == "matched" and s == 2:
                    jobs.compare(tag, mode, a[0], results[0])
        paths = {tag: np.vstack(v) for tag, v in all_results.items()}
        for tag, v in paths.items():
            group.append(dict(label=label, mode=mode, tag=tag, **envelope(v)))
            for other in ("Four_H_Kpair", "Four_H_G50", "v4"):
                if other not in paths or tag == other:
                    continue
                m = paths[other]
                delta.append(
                    dict(
                        label=label,
                        mode=mode,
                        tag=tag,
                        reference=other,
                        gain=(v[:, 0] > m[:, 0] + 1.0e-10).mean(),
                        dd=(v[:, 1] < m[:, 1] - 1.0e-10).mean(),
                        sharpe=(v[:, 4] > m[:, 4] + 1.0e-10).mean(),
                        win=(v[:, 2] > m[:, 2] + 1.0e-10).mean(),
                        both=(
                            (v[:, 4] > m[:, 4] + 1.0e-10)
                            & (v[:, 1] < m[:, 1] - 1.0e-10)
                        ).mean(),
                    )
                )
        print("故障", label, mode, flush=True)
    return dict(random=pd.DataFrame(group), relative=pd.DataFrame(delta))
