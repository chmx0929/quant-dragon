"""利润回吐与隔夜可换额度检验。不能在无法事前申报时，假设一张单成交后才提交另一张。"""

from __future__ import annotations

from hashlib import sha256
from itertools import product
from time import monotonic

import numpy as np
import pandas as pd

from . import batch, grid
from . import engine as e
from . import extension as ex
from . import local as lc
from . import rules as r
from .inputs import FIRST, check

LEVELS = [(0, 0, 0, 0)] + list(
    product((100, 150, 200, 250, 300), (0, 25, 50, 75, 100, 150), (0, 1), (0, 1))
)
W = (r.Funds(), r.KK, ex.G10, ex.FUNDS[-1], ex.FUNDS[4], ex.FUNDS[6])
GROUPS = ("budget", "protection", "combined")


def alloc(base, choice):
    w = W[choice]
    if base == "GK4":
        w = w._replace(a=100 - w.a, b=100 - w.b)
    return w


def model(base, kind, money=2):
    a = ex.anchor(kind) if kind != "relation" else lc.main(kind="part")
    left, right = a.left, a.right
    if base == "GK4":
        right = right._replace(arm=2, lead=50, br=0, life_b=4, trail=3)
    return lc.pair(left, right, alloc(base, money))


def equip(p, level, side):
    fast, slow = lc.parts(p)
    start, draw, full, cool = LEVELS[level]

    def change(z):
        return z._replace(
            protect=start,
            setback=draw,
            liquidate=full,
            cool=cool,
            share=z.share if full or not start or z.share < 100 else 50,
        )

    if side in ("fast", "both"):
        fast = change(fast)
    if side in ("slow", "both"):
        slow = change(slow)
    return lc.pair(fast, slow, p.funds)


def axes(group):
    if group == "budget":
        return dict(
            kind=("half", "relation"),
            money=range(6),
            expiry=(3, 4, 5),
            gate=range(3),
            cap=(60, 625, 70, 75, 85, 100),
            share=(25, 50, 75, 100),
            buy=(25, 50, 100),
            early=(1, 2, 3),
            edge=(10, 25, 40),
            price=(0, 25, 50),
        )
    if group == "protection":
        return dict(
            kind=("extend", "serial_part", "half", "relation"),
            money=range(6),
            expiry=(3, 4, 5),
            second=(6, 7, 8),
            side=("fast", "slow", "both"),
            level=range(len(LEVELS)),
        )
    if group == "combined":
        return dict(
            kind=("half", "relation"),
            money=(0, 1, 2, 3),
            expiry=(3, 4, 5),
            gate=(0, 1, 2),
            cap=(625, 75),
            second=(5, 7, 8),
            side=("both", "slow"),
            plus=(2, 4),
            level=[0]
            + [
                i
                for i, (k, d, j, c) in enumerate(LEVELS)
                if k in (150, 200, 300) and d in (0, 50, 100) and c == 0
            ],
            lead=(40, 50, 60),
            slow=(50, 60, 70),
        )
    raise KeyError(group)


def make(base, x):
    p = model(base, x["kind"], x["money"])
    f, s = lc.parts(p)
    f = f._replace(
        life=x["expiry"],
        feasible=x.get("gate", 0),
        cap=x.get("cap", f.cap),
        start=x.get("early", f.start),
        lead=x.get("lead", f.lead),
        share=x.get("share", f.share),
        parallel=x.get("buy", f.parallel),
        edge=x.get("edge", f.edge),
        bid_adj=x.get("price", f.bid_adj),
        extra=x.get("plus", f.extra),
    )
    s = s._replace(life=x.get("second", s.life), lead=x.get("slow", s.lead))
    return equip(lc.pair(f, s, p.funds), x.get("level", 0), x.get("side", "none"))


def recover(base, group, idx):
    a = axes(group)
    sel = np.unravel_index(int(idx), tuple(map(len, a.values())))
    return make(base, {k: v[j] for j, (k, v) in zip(sel, a.items(), strict=True)})


def setup(base, group):
    a = axes(group)
    jobs = np.empty((int(np.prod(list(map(len, a.values())))), 3), np.int32)
    sides = {}
    weights = {}
    for j, vals in enumerate(product(*a.values())):
        p = make(base, dict(zip(a, vals, strict=True)))
        jobs[j] = (
            sides.setdefault(p.left, len(sides)),
            sides.setdefault(p.right, len(sides)),
            weights.setdefault(p.funds, len(weights)),
        )
    return np.array(list(sides), np.int32), np.array(list(weights), np.int32), jobs


def analysis(data, base, group):
    args = setup(base, group)
    best, ok, raw, scenes, values = grid.robust(data, FIRST, args, base, details=True)
    n = len(data.days) - data.lo()
    axes0 = axes(group)
    ref = grid.calculate(
        data, data.lo(), batch.encode([*r.OLD.values(), ex.anchor()]), "matched"
    )
    hit = {k: grid.beat(best, x) for k, x in zip([*r.OLD, "D10"], ref, strict=True)}
    a, w, ix = args
    fast = a[ix[:, 0 if base == "KK4" else 1]]
    slow = a[ix[:, 1 if base == "KK4" else 0]]
    safer = fast[:, 29] > 0
    protect = (fast[:, 30] + slow[:, 30]) > 0
    dispersed = (slow[:, 3] != 6) & (fast[:, 3] != slow[:, 3]) & grid.okclean(best)
    active = (best[:, 14] >= 3) & (best[:, 15] >= 2) & (best[:, 16] >= 2)
    score = grid.value(best, n)
    floors = np.min(np.array(values)[:, :, 0], axis=0)
    ceilings = np.max(np.array(values)[:, :, 1], axis=0)
    summary = []
    winners = []
    distributions = []
    impacts = []
    center = []
    core = dict(group=group, base=base)

    def row(i):
        return dict(
            **core,
            idx=i,
            raw=raw[i],
            main=score[i],
            floor=floors[i],
            worst_dd=ceilings[i],
            **dict(zip(e.FIELDS, best[i], strict=True)),
        )

    for title, mask in dict(
        any=True,
        feasible=safer,
        protect=protect,
        clean=dispersed,
        active=active,
        clean_active=active & dispersed,
        clean_feasible=dispersed & safer,
        filled=safer & dispersed & active,
        limit=safer & dispersed & (fast[:, 21] == 625),
        limit_active=safer & dispersed & active & (fast[:, 21] == 625),
    ).items():
        mask = ok & mask
        if not mask.any():
            continue
        summary.append(
            dict(
                **core,
                kind=title,
                n=mask.sum(),
                median=np.median(best[mask, 0]),
                maximum=np.max(best[mask, 0]),
                max_sharpe=np.max(best[mask, 4]),
                min_dd=np.min(best[mask, 1]),
                **{"beat_" + k: (mask & v).sum() for k, v in hit.items()},
            )
        )
        for how, v in [
            ("peak", raw),
            ("gain", best[:, 0]),
            ("sharpe", best[:, 4]),
            ("main", score),
            ("stress", scenes[-1]),
            ("ratio", floors / (0.05 + ceilings)),
        ]:
            winners.append(
                dict(kind=title, how=how, **row(np.argmax(np.where(mask, v, -np.inf))))
            )
    cube = np.column_stack((best, values[-1][:, 0], values[-1][:, 1])).reshape(
        *(len(z) for z in axes0.values()), -1
    )
    for key, options in axes0.items():
        axis = np.moveaxis(cube, list(axes0).index(key), 0)
        for j, v in enumerate(options):
            z = axis[j].reshape(-1, cube.shape[-1])
            distributions.append(
                dict(
                    **core,
                    axis=key,
                    item=v,
                    n=len(z),
                    median=np.median(z[:, 0]),
                    win=np.median(z[:, 2]),
                    dd=np.median(z[:, 1]),
                    sharpe=np.median(z[:, 4]),
                    switches=np.median(z[:, 14]),
                    stress=np.median(z[:, -2]),
                )
            )
            if key not in ("gate", "level") or j == 0:
                continue
            dif = (axis[j] - axis[0]).reshape(-1, cube.shape[-1])
            impacts.append(
                dict(
                    **core,
                    axis=key,
                    item=v,
                    n=len(z),
                    changed=(abs(dif[:, 0]) > 1e-10).sum(),
                    gain=(dif[:, 0] > 1e-10).sum(),
                    risk=(dif[:, 1] < -1e-10).sum(),
                    win=(dif[:, 2] > 1e-10).sum(),
                    sharpe=(dif[:, 4] > 1e-10).sum(),
                    stress=(dif[:, -2] > 1e-10).sum(),
                    lower=(dif[:, -1] < -1e-10).sum(),
                    net=np.median(dif[:, 0]),
                    sr=np.median(dif[:, 4]),
                    pressure=np.median(dif[:, -2]),
                )
            )
    if group == "protection":
        ids = np.arange(len(best)).reshape(*(len(z) for z in axes0.values()))
        for i in ids[:, 2, 1, 1, :, :].ravel():
            center.append(row(i))
    digest = sha256(
        np.round(np.column_stack([best, raw, scenes.T]), 10).astype("<f8").tobytes()
    ).hexdigest()
    return (
        winners,
        summary,
        distributions,
        impacts,
        center,
        [dict(**core, positions=len(best), eligible=ok.sum(), digest=digest)],
    )


def run(data):
    check()
    out = {
        "peaks": [],
        "summary": [],
        "axes": [],
        "effects": [],
        "center": [],
        "size": [],
    }
    now = monotonic()
    for group, base in product(GROUPS, grid.BASES):
        a = analysis(data, base, group)
        for k, v in zip(out, a, strict=True):
            out[k] += v
        print(
            base, group, a[-1][0]["positions"], round(monotonic() - now, 1), flush=True
        )
    return {k: pd.DataFrame(v) for k, v in out.items()}
