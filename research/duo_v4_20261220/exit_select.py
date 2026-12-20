"""按领涨期限的独立和同步漂移评分，检验是否存在更宽的有效区间。"""

from __future__ import annotations

from hashlib import sha256

import numpy as np
import pandas as pd
from numba import njit, prange

from research.multi_v4_20261220.rules import SCENES

from . import basis as b
from . import exit_book as eb
from . import kernel as h
from . import surface as su

PIN = "9deac0b4e31c8e88777276b8396dc26a80e08ec0808881631b742fa99fbfb282"
MODES = (*b.MODES, "joint", "late")


@njit(cache=True, parallel=True)
def smooth(scores):
    out = np.full_like(scores, -1e6)
    for i in prange(len(scores)):
        if i % 5 == 0 or i % 5 == 4:
            continue
        for j in range(i + 1, len(scores)):
            if j % 5 == 0 or j % 5 == 4:
                continue
            for w in range(2, 7):
                vals = (
                    scores[i, j, w],
                    scores[i - 1, j, w],
                    scores[i + 1, j, w],
                    scores[i, j - 1, w],
                    scores[i, j + 1, w],
                    scores[i - 1, j - 1, w],
                    scores[i + 1, j + 1, w],
                    scores[i, j, w - 1],
                    scores[i, j, w + 1],
                )
                if min(vals) > -1e4:
                    out[i, j, w] = 0.5 * min(vals) + 0.5 * sum(vals) / 9
    return out


def scores(t, book, tr, lo, mode):
    m = SCENES.index(mode)
    all0 = eb.pool(t, book, lo, m, tr)
    check = np.array([i for i, a in enumerate(eb.META) if a[2] == "fixed"])
    ref = h.records(t, np.ascontiguousarray(book[check, :-1]), lo, m)
    np.testing.assert_array_equal(all0[check], ref)
    # 防止在同一股票上把已持有的头寸当作第二个独立入场。
    assert not (all0[:, 1:, 3].any(axis=0) & all0[:, :-1, 2].any(axis=0)).any()
    take = all0[:, :, 1].any(axis=0) | all0[:, :, 4].any(axis=0)
    raw = np.ascontiguousarray(all0[:, take])
    return h.pairs(
        raw, np.ascontiguousarray(t.day[lo:][take] // 100), len(all0[0]), b.SHARES
    )


def process(t, book, tr, log, choices, label, *, available=False):
    x, lo = b.train(t, label)
    if available:
        assert label == "early"
        label = "early_known"
    m = len(book)
    prior = eb.META.index(("W", "W", "fixed", 6))
    ids = np.arange(m, dtype=np.int32)
    val = np.zeros((m, m, len(b.SHARES)))
    worst = np.full_like(val, 1e6)
    modes = tuple(k for k in MODES if not (available and k == "joint"))
    for j, mode in enumerate(modes):
        out, diff, enough = scores(x, book, tr[: len(x.day)], lo, mode)
        assert np.isfinite(out).all()
        if label == "early" and mode == "joint":
            assert not enough.any()
        su.update(val, worst, enough, out, ids, out[prior, prior, 4, 0])
        log.append(
            dict(
                window=label,
                mode=mode,
                first=x.day[lo],
                last=x.day[-1],
                n=m,
                pairs=m * (m - 1) // 2 * 9,
                eligible=int(np.triu(enough, 1).sum() * 9),
                sha256=su.fingerprint(out, diff, enough),
            )
        )
        if not j:
            diverse = diff
            peaks = su.extremes(out, ids)
        if j == 2:
            standard = val * (0.4 / 3) + worst * 0.6
        del out
    center = val * (0.4 / len(modes)) + worst * 0.6
    near = smooth(center)
    same_gate = book[:, 7, None] == book[:, 7]
    fixed = book[:, 22] == 0
    duration = book[:, 2]
    unequal = duration[:, None] != duration
    apart = (duration[:, None] != 6) | (duration != 6)
    static = fixed[:, None] & fixed
    others = np.array([r[0] == "G" for r in eb.META])
    mixed = np.logical_xor(others[:, None], others)
    assert np.array_equal(mixed, ~same_gate)

    def show(value, tag, score=near):
        if value is None:
            return
        i, j, k = value
        choices.append(
            dict(
                window=label,
                kind=tag,
                left=i,
                right=j,
                share=b.SHARES[k],
                diverse=bool(diverse[i, j]),
                primary=standard[value],
                point=center[value],
                selected=score[value],
                duration_score=near[value],
                **{
                    s + field: v
                    for pos, s in ((i, "left_"), (j, "right_"))
                    for field, v in zip(
                        ("risk", "method", "exit", "m"), eb.META[pos], strict=True
                    )
                },
            )
        )

    for kind, mask in (
        ("robust", None),
        ("diverse", diverse),
        ("different", mixed),
        ("old", static),
        ("unequal", unequal),
        ("avoid", apart),
        ("fixed_avoid", static & apart),
        ("mixed_active", mixed & diverse),
        ("no_six", (duration[:, None] != 6) & (duration != 6)),
    ):
        show(su.top(near, mask), kind)
    simple = smooth(standard)
    show(su.top(simple), "standard", simple)
    show(su.top(center, np.ones_like(diverse)), "point", center)
    for ix, kind in ((1, "peak_gain"), (3, "peak_sr")):
        show(tuple(map(int, peaks[peaks[:, ix, 0].argmax(), ix, 1:])), kind)
    print("领涨卖点", label, len(choices), flush=True)


def search(a, q):
    assert (
        sha256(
            (b.HERE / "EXIT_PLAN.md").read_bytes().replace(b"\r\n", b"\n")
        ).hexdigest()
        == PIN
    )
    book = eb.grid(q)
    tr = eb.amplitude(a.tape)
    log = []
    picks = []
    for name in (*b.EFFECTIVE, "reg", "long", "recent"):
        process(a.tape, book, tr, log, picks, name)
    assert (
        sha256(
            (b.HERE / "EARLY_EXIT.md").read_bytes().replace(b"\r\n", b"\n")
        ).hexdigest()
        == "3d258a8013d7f56d8b72fc591df0051a0ca2346c8521fd5821aec70f9e3a8aff"
    )
    process(a.tape, book, tr, log, picks, "early", available=True)
    return dict(exit_choices=pd.DataFrame(picks), exit_grid=pd.DataFrame(log))


def chosen(picks):
    allp = {(r.window, r.kind): (r.left, r.right, r.share) for r in picks.itertuples()}
    schedules = {}
    fallback = (
        eb.META.index(("W", "W", "fixed", 6)),
        eb.META.index(("K", "K", "fixed", 6)),
        0.5,
    )
    for (window, k), row in allp.items():
        if window != "reg":
            continue
        schedules["exit_" + k] = {0: row}
        if all((label, k) in allp for label in b.EFFECTIVE):
            schedules["roll_" + k] = {
                d: allp[label, k] for label, d in b.EFFECTIVE.items()
            }
            schedules["old_" + k] = {0: allp["early", k]}
        elif all((label, k) in allp for label in ("post24", "post25", "early_known")):
            targets = {
                d: allp[label, k]
                for label, d in b.EFFECTIVE.items()
                if label != "early"
            }
            schedules["roll_" + k] = {b.G: fallback, **targets}
            schedules["known_" + k] = {b.G: allp["early_known", k], **targets}
            schedules["old_" + k] = {0: allp["early_known", k]}
    return schedules
