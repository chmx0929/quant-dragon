"""独立主仓、补充仓、共享记录与混仓。补充仓单独调价时沿用原市场门和资格。"""

from __future__ import annotations

from itertools import product
from math import ceil

import numpy as np
import pandas as pd

from .engine import FIELDS, grid, sim
from .rules import D2, FILTER, REF, STRESS, Rule
from .search import PERIODS
from .universe import G

# 所有方案形状于旧研究中出现，拼装后亦有首次使用的组合。冻结滚动仍有假设筛选污染。
CORE = {
    **REF,
    "WK14": REF["W"]._replace(weight=1),
    "WKflat": REF["W"]._replace(weight=0),
    "DK": D2._replace(gate=1),
    "SK": REF["Safety"]._replace(gate=1),
    "DKflat": D2._replace(gate=1, weight=0),
    "Dflat": D2._replace(weight=0),
}
CAPS = (0.625, 0.75, 0.875, 1.0)
SCALES = (0.25, 0.50, 0.75, 1.0)
FLAGS = (1, 2)
N = len(CAPS) * len(SCALES)


def press(r):
    return r._replace(rooms=2, cap=0.75, addon=0.50, priority=1)


def mainset():
    params = []
    org = []
    for (label, r), h, f, q in product(CORE.items(), FLAGS, range(20), range(9)):
        for alt in [-1, 0, 2] if r.gate == 1 else [-1, 1, 2]:
            org.append(label)
            params.append(
                press(r)._replace(test=f, priority=h, secondary=q, second_gate=alt)
            )
    b = np.repeat(np.array(params, float), N, axis=0)
    b[:, 11:13] = np.tile(list(product(CAPS, SCALES)), (len(params), 1))
    return b, org


def view(v):
    return Rule(
        *(
            float(x) if isinstance(y, float) else int(x)
            for x, y in zip(v, D2, strict=True)
        )
    )


def smooth_size(z):
    a = z.reshape(-1, len(CAPS), len(SCALES))
    s = a.copy()
    m = np.ones_like(a)
    for i in (1, 2):
        a1 = (slice(None),) * i + (slice(1, None),)
        a2 = (slice(None),) * i + (slice(None, -1),)
        s[a1] += a[a2]
        s[a2] += a[a1]
        m[a1] += 1
        m[a2] += 1
    return (s / m).ravel()


def choose(t, save=None):
    b, origin = mainset()
    picked = {}
    data = []
    values = []
    cuts = []
    index = {}
    joint = np.full(len(b), np.inf)
    mask = np.ones(len(b), bool)
    for label, (s, e) in PERIODS.items():
        lo, hi = t.day.searchsorted([s, e or 20990101])
        need = ceil((hi - lo) * 3 / 242)
        robust = np.full(len(b), np.inf)
        checks = []
        refs = {}
        for m, scene in enumerate(STRESS):
            x = grid(t, b, lo, hi, m, np.arange(11))
            checks.append(x)
            benchmark = sim(t, D2, s, scene, e, keep=False)
            refs[scene] = benchmark
            robust = np.minimum(robust, x[:, 0] - benchmark["score"])
        v = checks[0]
        # 不把挂名多仓算成解决了错失机会。实际新增和真正同时在仓天数都达标。
        more = (v[:, 9] >= need) & (v[:, 10] >= need)
        for point in checks:
            more &= point[:, 4] >= ceil((hi - lo) * 8 / 242)
        if label in ("Reg", "Full", "Recent"):
            joint = np.minimum(joint, robust)
            mask &= more
        smooth = smooth_size(robust)
        if save is not None:
            save(label, checks, smooth, robust)
        groups = {
            "Both": more,
            "Apart": more & (b[:, 19] == 1),
            "Shared": more & (b[:, 19] == 2),
            "Passive": v[:, 9] >= 1,
            "Ratio": more,
            "Rich": more,
        }
        if label == "Reg":
            for ref in ("D2", "W", "A", "Safety"):
                groups[ref + "2"] = more & np.repeat(np.array(origin) == ref, N)
            for h in FLAGS:
                for i, k in enumerate(FILTER[:20]):
                    pos = (b[:, 13] == i) & (b[:, 19] == h)
                    npos = pos & more
                    cuts.append(
                        dict(
                            priority=h,
                            test=k,
                            size=int(pos.sum()),
                            substantial=int(npos.sum()),
                            median=np.median(v[pos, 6]),
                            sharpe=v[npos, 6].max() if npos.any() else None,
                            median_gain=np.median(v[pos, 1]),
                            median_dd=np.median(v[pos, 2]),
                            median_n=np.median(v[pos, 4]),
                            median_extra=np.median(v[pos, 9]),
                            max_gain=v[npos, 1].max() if npos.any() else None,
                        )
                    )
        for name, valid in groups.items():
            criterion = (
                v[:, 6] if name == "Ratio" else (v[:, 1] if name == "Rich" else smooth)
            )
            j = int(np.argmax(np.where(valid, criterion, -np.inf)))
            assert valid[j]
            r = view(b[j])
            index[label, name] = r
            for scene, z in zip(STRESS, checks, strict=True):
                out = sim(t, r, s, scene, e, keep=False)
                np.testing.assert_allclose(z[j], list(out.values())[:11], atol=1.0e-11)
                data.append(
                    dict(
                        window=label,
                        start=s,
                        stop=e,
                        label=name,
                        origin=origin[j // N],
                        mode=scene,
                        id=j,
                        cases=len(b),
                        substantial=int(more.sum()),
                        robust=robust[j],
                        near=smooth[j],
                        **r.human(),
                        **out,
                    )
                )
        if label == "Reg":
            # 结构、交易条件都相同，只变总额和补充大小的局部邻域。
            for name in groups:
                r = index[label, name]
                j = next(
                    v["id"] for v in data if v["label"] == name and v["window"] == label
                )
                for u in range(j // N * N, j // N * N + N):
                    values.append(
                        dict(
                            tag=name,
                            center=u == j,
                            id=u,
                            cap=b[u, 11],
                            addon=b[u, 12],
                            robust=robust[u],
                            near=smooth[u],
                            **dict(zip(FIELDS[:11], v[u], strict=True)),
                        )
                    )
    ix = int(np.argmax(np.where(mask, smooth_size(joint), -np.inf)))
    assert mask[ix]
    picked["Protect"] = view(b[ix])
    for name in (
        "Both",
        "Apart",
        "Shared",
        "Passive",
        "Ratio",
        "Rich",
        "D22",
        "W2",
        "A2",
        "Safety2",
    ):
        picked["Pr" + name] = index["Reg", name]
    for name in ("Both", "Apart", "Shared"):
        picked["WalkPr" + name] = {
            v: index[w, name]
            for v, w in zip(
                (G, 20250101, 20260101), ("Pre", "Post24", "Post25"), strict=True
            )
        }
    picked.update({"Side" + name: press(r) for name, r in REF.items()})
    return dict(
        priority=pd.DataFrame(data),
        margins=pd.DataFrame(values),
        filters=pd.DataFrame(cuts),
    ), picked
