"""主网格。训练终点隐去未来行情，基准 W 的删单日只用当段已平仓收益。"""

from __future__ import annotations

from hashlib import sha256
from time import monotonic

import numpy as np
import pandas as pd
from numba import njit, prange

from research.duo_v4_20261220 import rotation as rt

from . import design as d
from . import engine as e
from . import fast

PIN = "426b951ef1474d81b60e90696cb2f940873ffb232d390bc9ac82c00b46a82d5d"
TERMS = len(d.TERMS)
PER = len(d.QUOTES) * len(d.models(6)) * TERMS
FIXED = d.WEIGHTS.index((50, 0))
EARLY = ("matched", "direct", "five", "directFive", "late", "omit")


def wtop(t, lo, tr):
    rules = np.array([d.template(3, "W")], float)
    v = e.track(
        t,
        rules,
        np.zeros(1, np.int32),
        lo,
        len(t.day),
        0,
        0,
        e.blank(t),
        tr,
        np.empty(0, np.bool_),
    )
    bought = np.flatnonzero(v[:, 7])
    sold = np.flatnonzero(v[:, 3])
    assert len(sold) <= len(bought) <= len(sold) + 1
    gains = np.log(v[sold, 0] / v[bought[: len(sold)] - 1, 0])
    rank = np.argsort(-gains, kind="stable")[:3]
    assert len(rank) == 3 and gains[rank].min() > 0
    return pd.DataFrame(
        dict(
            buy=t.day[lo + bought[rank]], end=t.day[lo + sold[rank]], growth=gains[rank]
        )
    )


def scopes(t, lo, tr, window):
    top = wtop(t, lo, tr)
    for mode in EARLY if window == "early" else d.METHODS:
        event = e.blank(t)
        if mode == "omit":
            event[t.day.searchsorted(top.buy), 0] = -1
        yield (
            ("joint" if mode == "directFive" else mode),
            ("matched" if mode == "omit" else mode),
            event,
        )


def reference(t, lo, key, mode, ev, tr, choice=None):
    pair = choice or d.baseline(key)
    g, stat, x, y = e.view(t, pair, t.day[lo], mode, ev, tr=tr)
    out = rt.evaluate(x, y, g.target.to_numpy(), t.day[lo:] // 100)
    np.testing.assert_allclose(
        np.array(out)[[1, 2, 3, 4, 5]],
        [stat[k] for k in ("gain", "dd", "win", "n", "sharpe")],
        atol=1.0e-10,
    )
    return np.array(out)[[0, 1, 2, 5, 4, 3]]


def weights():
    # 固定 50 的左右邻居为 45、55，动态 15 的内邻居取固定 50。
    return np.array(
        [(k - 1 if k else -1, k + 1 if k < 18 else -1) for k in range(19)]
        + [(20, -1), (19, 9), (9, 22), (21, -1)],
        np.int32,
    )


@njit(cache=True, parallel=True)
def neighbors(z, neighbors_a, neighbors_b, w):
    val = np.zeros_like(z)
    minimum = np.zeros_like(z)
    for i in prange(z.shape[0]):
        for j in range(z.shape[1]):
            for k in range(z.shape[2]):
                count = 1
                total = m = z[i, j, k]
                for s in range(2):
                    x = neighbors_a[i, s]
                    y = neighbors_b[j, s]
                    v = w[k, s]
                    if x >= 0:
                        total += z[x, j, k]
                        m = min(m, z[x, j, k])
                        count += 1
                    if y >= 0:
                        total += z[i, y, k]
                        m = min(m, z[i, y, k])
                        count += 1
                    if x >= 0 and y >= 0:
                        total += z[x, y, k]
                        m = min(m, z[x, y, k])
                        count += 1
                    if v >= 0:
                        total += z[i, j, v]
                        m = min(m, z[i, j, v])
                        count += 1
                val[i, j, k] = total / count
                minimum[i, j, k] = m
    return val, minimum


def near(size=PER, life=TERMS):
    return np.array(
        [
            (j - 1 if j % life else -1, j + 1 if (j + 1) % life else -1)
            for j in range(size)
        ],
        np.int32,
    )


class Matrix:
    def __init__(self):
        self.values = []
        self.base = []
        self.ok = []
        self.anchor = None

    def add(self, x, base, n):
        self.values.append(np.ascontiguousarray(x[:, :, :, 0] - base[0]))
        self.base.append(base)
        self.ok.append(x[:, :, :, 4] * 242 >= n * 8)
        if self.anchor is None:
            self.anchor = np.ascontiguousarray(x[:, :, :, [1, 2, 3, 4, 5]])
        return self.values[-1]

    def merit(self, omit=-1):
        rows = [v for i, v in enumerate(self.values) if i != omit]
        good = np.logical_and.reduce([v for i, v in enumerate(self.ok) if i != omit])
        return 0.5 * np.mean(rows, axis=0) + 0.3 * np.minimum.reduce(rows) + 0.2 * rows[
            0
        ], good


def groups(a, b):
    lx = np.array([p.life for p in a])[:, None, None]
    ly = np.array([p.life for p in b])[None, :, None]
    no = (
        np.array([6 not in d.scheduled(p) for p in a])[:, None, None]
        & np.array([6 not in d.scheduled(p) for p in b])[None, :, None]
    )
    same = lx == ly
    t1 = np.array([p.first > 0 for p in a])[:, None, None]
    t2 = np.array([p.first > 0 for p in b])[None, :, None]
    f1 = np.array([not any(p[8:]) for p in a])[:, None, None]
    f2 = np.array([not any(p[8:]) for p in b])[None, :, None]
    simple = (~same) & no
    eq = np.arange(len(d.WEIGHTS)) == FIXED
    static = np.array([not step for m, step in d.WEIGHTS])
    return dict(
        all=True,
        same=same,
        unequal=~same,
        one6=(lx == 6) ^ (ly == 6),
        both6=(lx == 6) & (ly == 6),
        avoid=no,
        main=simple,
        whole=simple & ~t1 & ~t2,
        fixed=simple & f1 & f2,
        dynamic=simple & ~t1 & ~t2 & ~(f1 & f2),
        split=simple & (t1 | t2),
        both=simple & t1 & t2,
        mixed=simple & (t1 ^ t2),
        stagger=simple & (((lx <= 5) & (ly >= 7)) | ((lx >= 7) & (ly <= 5))),
        static=simple & static,
        equal=simple & eq,
        rotate=simple & ~static,
    )


def peak(score, mask):
    i = np.unravel_index(np.where(mask, score, -np.inf).argmax(), score.shape)
    if not np.broadcast_to(mask, score.shape)[i]:
        return None
    return i


def choice(book, key, i):
    a, c = d.FAMILY[key]
    return d.Pair(book[PER * a + i[0]], book[PER * c + i[1]], *d.WEIGHTS[i[2]])


def select(window, key, matrix, book, labels):
    a, c = d.FAMILY[key]
    left = book[PER * a : PER * (a + 1)]
    right = book[PER * c : PER * (c + 1)]
    group = groups(left, right)
    raw, ok = matrix.merit()
    smooth, lower = neighbors(raw, near(), near(), weights())
    centered = np.array([min(v, 100 - v) - abs(delta) >= 25 for v, delta in d.WEIGHTS])
    valid = ok & centered
    picks = []
    quant = []

    def add(name, score, mask):
        loc = peak(score, mask)
        if loc is None:
            return
        i, j, k = loc
        x, y = left[i], right[j]
        middle, delta = d.WEIGHTS[k]
        picks.append(
            dict(
                window=window,
                family=key,
                kind=name,
                idx_a=PER * a + i,
                idx_b=PER * c + j,
                weight=k,
                a=labels[i],
                b=labels[j],
                la=x.life,
                lb=y.life,
                middle=middle,
                shift=delta,
                score=score[loc],
                smooth=smooth[loc],
                raw=raw[loc],
                low=lower[loc],
                eligible=int(np.broadcast_to(mask, score.shape).sum()),
                fourth=("directFive" if window == "early" else "joint"),
                **dict(zip(fast.COLUMNS[1:], matrix.anchor[loc], strict=True)),
                **{k0: v[loc] for k0, v in zip(d.METHODS, matrix.values, strict=True)},
            )
        )

    for name, mask in group.items():
        add(name, smooth, valid & mask)
    for name, value in (
        ("peak", raw),
        ("plateau", lower),
        ("matched_only", matrix.values[0]),
        ("gain", matrix.anchor[:, :, :, 0]),
        ("sharpe", matrix.anchor[:, :, :, 2]),
    ):
        add(name, value, ok)
        add("clean_" + name, value, valid & group["main"])
    add("broad", smooth, ok)
    add("broad_main", smooth, ok & group["main"])
    for j in range(len(d.WEIGHTS)):
        add(
            "weight_" + str(j),
            smooth,
            ok & group["main"] & (np.arange(len(d.WEIGHTS)) == j),
        )
    for j in range(len(d.METHODS)):
        if j == 0:
            continue
        s, eligible = matrix.merit(j)
        t, _ = neighbors(s, near(), near(), weights())
        add("without_" + d.METHODS[j], t, eligible & centered & group["main"])
    for name in ["all", "main", "fixed", "whole", "split", "one6", "both6"]:
        use = valid & group[name]
        r = smooth[use]
        if not len(r):
            continue
        quant.append(
            dict(
                window=window,
                family=key,
                kind=name,
                n=len(r),
                positive=int((r > 0).sum()),
                center=int(((raw > 0) & use).sum()),
                all_improve=int(((np.minimum.reduce(matrix.values) > 0) & use).sum()),
                p01=np.quantile(r, 0.01),
                p10=np.quantile(r, 0.1),
                median=np.median(r),
                p90=np.quantile(r, 0.9),
                p99=np.quantile(r, 0.99),
                high=r.max(),
            )
        )
    # 只保留按持有日和分批类型分组的最优位置，避免以完整立方体占用用户磁盘。
    return picks, quant


def terms(t):
    # 主报价、原左侧分配固定。原型单独交叉 3 至 10 日。
    out = []
    for window in d.DATES:
        z, lo = d.b.train(t, window)
        tr = d.atr(z)
        for key in d.FAMILY:
            pairs = [d.baseline(key, i, j) for i in range(3, 11) for j in range(3, 11)]
            plans = list(
                dict.fromkeys(side for p in pairs for side in (p.left, p.right))
            )
            idx = np.array([(plans.index(p.left), plans.index(p.right)) for p in pairs])
            for stage, mode, ev in scopes(z, lo, tr, window):
                block = fast.batch(
                    z, np.array(plans, float), lo, mode, ev, tr, [(50, pairs[0].shift)]
                )
                scores = fast.specific(
                    block.raw, block.months, block.weights, block.days, block.ids[idx]
                )[:, 0]
                for p, s in zip(pairs, scores, strict=True):
                    out.append(
                        dict(
                            window=window,
                            mode=stage,
                            family=key,
                            la=p.left.life,
                            lb=p.right.life,
                            **dict(zip(fast.COLUMNS, s, strict=True)),
                        )
                    )
    return pd.DataFrame(out)


def run(t):
    d.verify("GRID_PLAN.md", PIN)
    started = monotonic()
    meta, book = d.design()
    labels = (meta["quote"] + "_" + meta["model"]).to_list()
    tables = dict(legs=meta)
    original = terms(t)
    tables["holding"] = original
    details = []
    picks = []
    quant = []
    notes = []
    gaps = []
    stages = []
    for window in d.DATES:
        z, lo = d.b.train(t, window)
        tr = d.atr(z)
        notes.append(wtop(z, lo, tr).assign(window=window))
        for key, (a, c) in d.FAMILY.items():
            matrix = Matrix()
            ii = PER * a + np.arange(PER)
            jj = PER * c + np.arange(PER)
            for stage, mode, ev in scopes(z, lo, tr, window):
                block = fast.batch(z, np.array(book, float), lo, mode, ev, tr)
                base = reference(z, lo, key, mode, ev, tr)
                x = fast.grid(block, ii, jj)
                p = d.baseline(key)
                loc = (
                    book.index(p.left) - ii[0],
                    book.index(p.right) - jj[0],
                    d.WEIGHTS.index((50, p.shift)),
                )
                np.testing.assert_allclose(x[loc], base, atol=2.0e-10, rtol=1.0e-10)
                y = original[
                    (original.window == window)
                    & (original.family == key)
                    & (original["mode"] == stage)
                    & (original.la == 6)
                    & (original.lb == 6)
                ]
                np.testing.assert_allclose(
                    y[fast.COLUMNS].iloc[0], base, atol=2.0e-10, rtol=1.0e-10
                )
                diff = matrix.add(x, base, block.days)
                details.append(
                    dict(
                        window=window,
                        family=key,
                        mode=stage,
                        actual=mode,
                        first=z.day[lo],
                        last=z.day[-1],
                        days=block.days,
                        positions=diff.size,
                        qualified=int(matrix.ok[-1].sum()),
                        ahead=int((diff > 0).sum()),
                        left=len(np.unique(block.ids[ii])),
                        right=len(np.unique(block.ids[jj])),
                        digest=sha256(np.rint(diff * 1.0e8).astype("<i8")).hexdigest(),
                        **dict(zip(fast.COLUMNS, base, strict=True)),
                    )
                )
                del x, block
            chosen, distr = select(window, key, matrix, book, labels)
            picks.extend(chosen)
            quant.extend(distr)
            del matrix
            for row in chosen:
                if row["kind"] not in (
                    "main",
                    "split",
                    "whole",
                    "fixed",
                    "dynamic",
                    "all",
                    "clean_plateau",
                    "mixed",
                    "both",
                    "without_joint",
                    "equal",
                    "rotate",
                ):
                    continue
                pair = d.Pair(
                    book[row["idx_a"]], book[row["idx_b"]], row["middle"], row["shift"]
                )
                for stage, mode, ev in scopes(z, lo, tr, window):
                    val = reference(z, lo, key, mode, ev, tr, pair)
                    np.testing.assert_allclose(
                        val[0] - reference(z, lo, key, mode, ev, tr)[0],
                        row[stage],
                        rtol=1.0e-10,
                        atol=1.0e-10,
                    )
                    stages.append(
                        dict(
                            window=window,
                            family=key,
                            kind=row["kind"],
                            mode=stage,
                            actual=mode,
                            **dict(zip(fast.COLUMNS, val, strict=True)),
                        )
                    )
            if window == "early":
                for label, p in [("original", d.baseline(key))] + [
                    (
                        row["kind"],
                        d.Pair(
                            book[row["idx_a"]],
                            book[row["idx_b"]],
                            row["middle"],
                            row["shift"],
                        ),
                    )
                    for row in chosen
                    if row["kind"] in ("main", "split", "whole", "without_joint")
                ]:
                    g, v, u, w = e.view(z, p, z.day[lo], "joint", tr=tr)
                    gaps.append(
                        dict(
                            family=key,
                            kind=label,
                            delays=int(g.delayed.sum()),
                            firstbuy=g.index[g.bought > 0].min(),
                            held=g.held.iloc[-1],
                            **v,
                        )
                    )
            print(
                window,
                key,
                len(chosen),
                round(monotonic() - started, 1),
                "s",
                flush=True,
            )
    tables.update(
        picks=pd.DataFrame(picks),
        bench=pd.DataFrame(details),
        quartiles=pd.DataFrame(quant),
        omitted=pd.concat(notes),
        unavailable=pd.DataFrame(gaps),
        subsets=pd.DataFrame(stages),
    )
    return tables, {"subsets", "holding"}


def read_pair(row):
    _, book = d.design()
    return d.Pair(
        book[int(row.idx_a)], book[int(row.idx_b)], int(row.middle), int(row["shift"])
    )
