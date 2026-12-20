"""在训练段物理截断，逐个信号见证可见时点。所有截面特征在第一次初始化时序固定。"""

from __future__ import annotations

from hashlib import sha256

import numpy as np
import pandas as pd

from . import joint, priority, tilts
from .audit import verify
from .engine import clock, grid, walk
from .rules import STRESS, space
from .search import PERIODS
from .universe import MAIN, G, Tape


def original(p, lab):
    from research.d2w_v4_20261220 import causal, designs
    from research.d2w_v4_20261220.accounts import use

    ix = {**designs.codes(), "Safety": 1855425, "Best": 8559357, "Stable": 6866625}
    return causal.clock_check(p, lab, use(lab, ix), ix)


def short(t, j, physical=False):
    def fix(v):
        return np.ascontiguousarray(v).copy() if physical else v

    return Tape(
        *(
            fix(v)
            for v in [
                t.day[:j],
                t.code[:j],
                t.leg[:j],
                t.calm[:j],
                t.weak[:j],
                t.skip[:j],
                t.budget[:, :, :j],
                t.corr[:, :j],
                t.bars[:j],
                t.depth[:j],
            ]
        )
    )


def slice_rules(a, q):
    t = a.tape
    columns = sorted(
        {
            r.weight
            for v in q.values()
            for r in (v.values() if isinstance(v, dict) else [v])
        }
    )
    translate = {j: i for i, j in enumerate(columns)}

    def trim(v):
        if isinstance(v, dict):
            return {k: trim(rule) for k, rule in v.items()}
        return v._replace(weight=translate[v.weight])

    return t._replace(budget=np.ascontiguousarray(t.budget[:, columns])), {
        k: trim(v) for k, v in q.items()
    }


def prefixes(a, q):
    t, policies = slice_rules(a, q)
    rows = []
    for k, r in policies.items():
        start = G if isinstance(r, dict) else MAIN
        book, ix = clock(t, r)
        lo = t.day.searchsorted(start)
        none = np.empty((0, 2), np.int32)
        for mode in (0, 2):
            n = 0
            y = walk(t, book, ix, lo, len(t.day), mode, none, True)[1]
            for j in range(lo + 1, len(t.day) + 1):
                x = short(t, j)
                z = walk(x, book, ix[:j], lo, len(x.day), mode, none, True)[1]
                assert np.array_equal(y[: len(z)], z), (k, mode, j)
                n += len(z)
            rows.append(
                dict(
                    tag=k,
                    start=start,
                    mode=STRESS[mode],
                    prefixes=len(y),
                    rows=n,
                    columns=y.shape[1],
                    max_diff=0.0,
                )
            )
    return pd.DataFrame(rows)


def features(a, f):
    t = a.tape
    checks = []
    for s in (20230101, 20230410, 20250101, 20260101, 20260511, 20261001):
        j = t.day.searchsorted(s)
        z = tilts.factors(a, False, j)
        pd.testing.assert_frame_equal(z, f.iloc[:j], check_exact=True)
        checks.append(
            dict(
                first=t.day[0],
                last=t.day[j - 1],
                stop=s,
                rows=j,
                columns=len(f.columns),
                max_diff=0.0,
            )
        )
    # 逐个信号重新计算与可能在仓的历史候选过去收盘涨跌幅的相关性。
    rows = []
    for i in np.flatnonzero(t.code >= 0):
        for d in np.unique(t.code[max(0, i - 32) : i]):
            if d < 0:
                continue
            for j, n in enumerate([20, 60]):
                u = t.bars[max(0, i - n + 1) : i + 1, [d, t.code[i]]]
                ok = (u[:, :, [0, 1, 4]] > 0).all(axis=(1, 2))
                exp = 1.0
                if ok.sum() >= n * 0.75:
                    r = u[ok, :, 4] / u[ok, :, 0] - 1
                    if np.std(r, axis=0).min() > 1e-10:
                        exp = np.corrcoef(r.T)[0, 1]
                diff = abs(t.corr[j, i, d] - exp)
                assert diff < 1e-10
                rows.append(
                    dict(
                        day=t.day[i],
                        current=a.names[t.code[i]],
                        other=a.names[d],
                        n=n,
                        rho=exp,
                        diff=diff,
                    )
                )
    return dict(factor_cut=pd.DataFrame(checks), corr_check=pd.DataFrame(rows))


def audit_sample(a, f):
    # 独立慢速实现，覆盖所有次仓条件、补充退出、同日多笔平仓和真实穿价。
    rng = np.random.default_rng(2026122091)
    rows = []
    for gridname, b in [
        ("Base", space()),
        ("Priority", priority.mainset()[0]),
        ("Joint", joint.create(f)[2]),
    ]:
        used = {0, len(b) - 1, *rng.integers(0, len(b), size=62)}
        for h in (13, 20):
            for v in np.unique(b[:, h]):
                used.add(int(np.flatnonzero(b[:, h] == v)[0]))
        for j, ix in enumerate(sorted(used)):
            r = priority.view(b[ix])
            start = [MAIN, G, G][j % 3]
            mode = [
                "matched",
                "direct",
                "five",
                "late",
                "floor",
                "tick",
                "joint",
                "lateAll",
                "strictOpen",
                "adverse",
                "onecent",
            ][j % 11]
            z, d, err = verify(a, r, start, mode)
            rows.append(
                dict(
                    family=gridname,
                    id=ix,
                    tag=r.test,
                    secondary=r.secondary,
                    start=start,
                    mode=mode,
                    days=len(z),
                    held=int(z.held.max()),
                    delayed=int(z.delayed.sum()),
                    n=int(z.sold.sum()),
                    double=int((z.sold > 1).sum()),
                    conflict=int(((z.bought > 0) & (z.sold > 0)).sum()),
                    error=err,
                )
            )
    return pd.DataFrame(rows)


class Witness:
    """用账户指标原字节的摘要核对实际训练窗，避免保存超大网格文件。"""

    def __init__(self):
        self.saved = {}

    @staticmethod
    def digest(x):
        return sha256(np.ascontiguousarray(x[:, :11]).tobytes()).hexdigest()

    def hook(self, study):
        def capture(label, x, *_):
            if not PERIODS[label][1]:
                return
            if isinstance(x, dict):
                x = [x[m] for m in STRESS]
            self.saved[study, label] = [self.digest(z) for z in x]

        return capture

    def linked(self, label, scene, x):
        if PERIODS[label][1]:
            self.saved.setdefault(("Joint", label), []).append(self.digest(x))

    def verify(self, a, f):
        rows = []
        for study in ("Base", "Priority", "Joint"):
            if study == "Base":
                b = space()
            elif study == "Priority":
                b = priority.mainset()[0]
            else:
                b = joint.create(f)[2]
            for label, (s, e) in PERIODS.items():
                if not e:
                    continue
                lo, hi = a.tape.day.searchsorted([s, e])
                u = short(a.tape, hi, True)
                for j, mode in enumerate(STRESS):
                    result = grid(u, b, lo, len(u.day), j, np.arange(11))
                    digest = self.digest(result)
                    assert self.saved[study, label][j] == digest, (study, label, j)
                    rows.append(
                        dict(
                            family=study,
                            window=label,
                            mode=mode,
                            begin=u.day[lo],
                            last=u.day[-1],
                            stop=e,
                            rows=len(b),
                            sha=digest,
                        )
                    )
        return pd.DataFrame(rows)
