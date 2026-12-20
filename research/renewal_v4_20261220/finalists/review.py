"""历史风险标题敏感性。枚举不确定标题复核结果，严格区分收盘否决和次晨取消。

只把既有首名作为待复核对象，不推断标题就是风险，不补选第二名。预先明确风险命中的
日期从不放行。这里没有真实历史晨核，不能据此宣称已经排除所有未结事项。
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np
from numba import njit, prange

from research.exit_v4_20261220 import design
from research.rotation_v4_20261220 import engine as previous
from research.rotation_v4_20261220 import rules as old
from research.rotation_v4_20261220 import stress
from research.rotation_v4_20261220.inputs import Feed, Tape

from .. import account, rules
from .. import common as c
from ..inputs import FIRST, OLD
from . import library as lib


@njit(cache=True, parallel=True)
def all_cases(
    t, aux, arms, funds, idx, lo, original, mode, lag, seeds, morning, base, z
):
    blank = np.empty((0, 0, 0))
    day = np.empty((0, 0))
    empty = np.empty(0)
    for mask in prange(len(z)):
        codes = t.code.copy()
        ev = base.copy()
        hist = aux[4].copy()
        for j in range(len(seeds)):
            if mask & (1 << j):
                at = seeds[j]
                if morning:
                    ev[at + 1, 0] = -1
                else:
                    codes[at] = -1
        # 每个被去掉的首名只影响信号之后最多 20 天的活跃度。既有持仓不清零。
        if not morning:
            for j in range(len(seeds)):
                if not mask & (1 << j):
                    continue
                at = seeds[j]
                for i in range(at + 1, min(len(codes), at + 21)):
                    yes = -1
                    for n in range(20):
                        if codes[i - 1 - n] >= 0:
                            yes = 1
                        hist[i, n] = yes
        tape = Tape(
            t.day,
            codes,
            t.leg,
            t.calm,
            t.weak,
            t.skip,
            t.budget,
            t.corr,
            t.bars,
            t.depth,
        )
        feed = Feed(tape, aux[0], aux[1], aux[2], aux[3], hist)
        if original:
            previous.trade(
                feed,
                arms,
                funds,
                idx,
                lo,
                len(t.day),
                mode,
                lag,
                ev,
                z[mask],
                day,
                blank,
                blank,
                empty,
            )
        else:
            account.trade(
                feed,
                arms,
                funds,
                idx,
                lo,
                len(t.day),
                mode,
                lag,
                ev,
                z[mask],
                day,
                blank,
                blank,
                empty,
            )


def cases(s, k, p, b, mode, seeds, morning):
    original = k in OLD
    if original:
        left, right, w, idx = old.book(s.t, p)
        arms = np.stack([left, right], axis=1)
    else:
        par, idx = rules.book(s.t, p)
        arms, w = account.split(par)
    z = np.empty((1 << len(seeds), account.NSTAT))
    all_cases(
        s.t,
        s.feed[1:],
        arms,
        w,
        idx,
        s.lo(b),
        original,
        *account.mode_arg(mode),
        seeds,
        morning,
        account.faults(s.t),
        z,
    )
    assert np.isfinite(z).all()
    for mask in (
        0,
        1,
        len(z) - 1,
        z[:, 0].argmin(),
        z[:, 0].argmax(),
        z[:, 1].argmax(),
    ):
        ev = account.faults(s.t)
        code = s.t.code.copy()
        chosen = seeds[(mask & (1 << np.arange(len(seeds)))) > 0]
        if morning:
            ev[chosen + 1, 0] = -1
        else:
            code[chosen] = -1
        tape = s.t._replace(code=code)
        hist = np.column_stack([design.history(tape, n) for n in range(1, 21)]).astype(
            np.int8
        )
        data = replace(s, feed=s.feed._replace(t=tape, hist=hist))
        stat = c.stats(data, k, p, b, mode, ev)
        np.testing.assert_allclose(stat, z[mask], atol=1e-8, rtol=0)
    return z


def testing(out, src, config, b, mode, stage, seeds):
    common = {}
    for k, s, p in lib.books(src, config):
        if k in ("FS", "MaxR"):
            continue
        z = cases(s, k, p, b, mode, seeds, stage == "morning")
        gain = z[:, 0]
        low = int(gain.argmin())
        info = dict(tag=k, start=b, mode=mode, timing=stage)
        out["summary"].append(
            dict(
                **info,
                events=len(seeds),
                paths=len(z),
                base=gain[0],
                veto_all=gain[-1],
                worst=gain.min(),
                best=gain.max(),
                maxdd=z[:, 1].max(),
                least_win=z[:, 2].min(),
                low_sr=z[:, 4].min(),
                unique=len(np.unique(np.round(gain, 10))),
                mask=low,
                dates=" ".join(
                    str(src.days[i]) for j, i in enumerate(seeds) if low & (1 << j)
                ),
            )
        )
        for j, i in enumerate(seeds):
            q = z[1 << j]
            out["singles"].append(
                dict(
                    **info,
                    signal=s.days[i],
                    symbol=s.names[s.t.code[i]],
                    gain=q[0],
                    dd=q[1],
                    win=q[2],
                    base=gain[0],
                    log_delta=np.log1p(gain[0]) - np.log1p(q[0]),
                )
            )
        if k in ("v4", "L45_U", "GH40", "GH45"):
            common[k] = z
        for ref, a in common.items():
            if ref == k:
                continue
            gap = gain - a[:, 0]
            out["relative"].append(
                dict(
                    **info,
                    ref=ref,
                    n=len(z),
                    n_loss=int(np.sum(gap < -1e-9)),
                    min_gap=gap.min(),
                    max_gap=gap.max(),
                    min_log=(np.log1p(gain) - np.log1p(a[:, 0])).min(),
                    max_dd_gap=(z[:, 1] - a[:, 1]).max(),
                )
            )
    print("标题复核", b, stage, mode, len(z), flush=True)


def run(data, config):
    src = c.strict(data)
    h = stress.alerts(src)
    assert h.hits.sum() == 0
    veto = h[h.case + h.review + h.unlock > 0].sort_values("signal")
    out = c.collection()
    out["titles"].append(veto)
    for b in lib.CUTS:
        seeds = src.days.searchsorted(
            veto.loc[veto.signal >= b, "signal"].to_numpy()
        ).astype(np.int32)
        assert len(seeds) == (15 if b == FIRST else 9) and min(seeds) >= 20
        assert np.all(src.t.code[seeds] >= 0)
        for mode in ("matched", "joint_late"):
            for stage in ("close", "morning"):
                testing(out, src, config, b, mode, stage, seeds)
    return c.join(out)
