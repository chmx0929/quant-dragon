"""分支分工和深回落方案。不读成交后的信息来定义任何一个实际订单。"""

from __future__ import annotations

from dataclasses import replace
from hashlib import sha256
from itertools import product

import numpy as np
import pandas as pd

from research.multi_v4_20261220 import engine, priority, tilts

from . import basis as b
from . import sizing, surface, wider

PIN = "04e81d44dfa397c9da39227a0e28522ad2dedafdfa5980923d7ad53b36a99697"
BUY = ((0, 0), (10, 10), (0, 20), (50, 50), (100, 100), (200, 200), (300, 300))
LIFE = ((5, 3), (6, 3), (6, 4), (7, 4))
SELL = tuple(product(LIFE, (2, 3), (25, 40)))
ARMS = ("W", "K", "G", "S", "D2", "Amt15")
SUBS = ("both", "leader", "breakout")
NORM = 1809


def shapes(a, f, q):
    aux = {
        **{k: q[k] for k in ARMS[:-1]},
        "Amt15": tilts.apply(
            q["W"]._replace(weight=3), tilts.series(f).index(("amount", 1, 0.15)), f
        ),
    }
    t = a.tape
    assert t.budget.shape[1] == NORM
    extra = []
    labels = {}
    for k, r in aux.items():
        labels[k, "both"] = r
        for leg, name in enumerate(SUBS[1:]):
            labels[k, name] = r._replace(weight=NORM + len(extra))
            extra.append(t.budget[:, r.weight, :] * (t.leg[None, :] == leg))
    new = t._replace(budget=np.concatenate((t.budget, np.stack(extra, axis=1)), axis=1))
    return replace(a, tape=new), labels


def decode(r, f):
    if r.weight < NORM:
        return "both", tilts.decode(r.weight, f)
    k, j = divmod(r.weight - NORM, 2)
    ids = [
        2,
        1399,
        655,
        1,
        1,
        tilts.apply(
            b.REF["W"]._replace(weight=3), tilts.series(f).index(("amount", 1, 0.15)), f
        ).weight,
    ]
    return SUBS[j + 1], tilts.decode(ids[k], f)


def rejected(t, s, r):
    # 只在已结束的指定窗口内用 W 的实现盈亏做反证。每笔按入场前账户净值归一。
    x, _ = engine.sim(t, r, int(t.day[s]))
    i = np.flatnonzero(x.bought)
    j = np.flatnonzero(x.sold)
    ch = np.log(x.nav / x.nav.shift(fill_value=1.0)).cumsum().to_numpy()
    score = ch[j] - np.r_[0.0, ch][i[: len(j)]]
    idx = np.argsort(-score, kind="stable")[:3]
    assert min(score[idx]) > 0
    dates = s + i[idx]
    y = t.bars.copy()
    y[dates, :, 9] = 0
    return t._replace(bars=y), dates, score[idx]


def sample(t, book, s, base):
    n = len(t.day) - s
    valid = np.ones(len(book), bool)
    scores = []
    for mode in b.MODES:
        v = engine.grid(
            t,
            book,
            s,
            len(t.day),
            engine.SCENES.index(mode),
            np.arange(len(engine.FIELDS)),
        )
        score = wider.score(v, n)
        scores.append(score - score[base])
        valid &= v[:, 4] * 242 >= n * 2
    val = np.min(scores, axis=0) * 0.60 + np.mean(scores, axis=0) * 0.40
    # 完整的 4×2×2 退出条件，和上轮相同的邻域思路。
    nb = surface.neighborhood((4, 2, 2), len(book) // len(SELL))
    total = val.copy()
    den = np.ones_like(val)
    for idx in nb.T:
        ok = (idx >= 0) & valid[idx]
        total[ok] += val[idx[ok]]
        den[ok] += 1
    return np.where(valid, total / den, -1e6), val


def run(a, f, q):
    assert (
        sha256(
            (b.HERE / "SEPARATION.md").read_bytes().replace(b"\r\n", b"\n")
        ).hexdigest()
        == PIN
    )
    expanded, keys = shapes(a, f, q)
    meta = [(k, m, d) for k, m in keys for d in BUY]
    allrules = [
        b.change(keys[k, m], (*d, *life, risk, ask, 2))
        for k, m, d in meta
        for life, risk, ask in SELL
    ]
    idx = allrules.index(q["W"])
    raw, origin_book = b.block(expanded, allrules)
    selected = []
    origins = []
    counts = []
    missed = []
    for name in (*b.EFFECTIVE, "reg"):
        tmp, s = b.train(raw, name)
        group, point = sample(tmp, origin_book, s, idx)
        use = [allrules.index(keys[k, "both"]) for k in ARMS]
        for i in range(len(meta)):
            subset = group[i * len(SELL) : (i + 1) * len(SELL)]
            j = i * len(SELL) + int(np.argmax(subset))
            if group[j] > -1e4 and j not in use:
                use.append(j)
        templates = [allrules[j] for j in use]
        left = np.asarray([meta[j // len(SELL)][1] == "leader" for j in use])
        right = np.asarray([meta[j // len(SELL)][1] == "breakout" for j in use])
        deep = np.asarray([allrules[j].la >= 50 for j in use])
        for ix, j in enumerate(use):
            k, m, _ = meta[j // len(SELL)]
            origins.append(
                dict(
                    window=name,
                    ix=ix,
                    source=j,
                    template=k,
                    part=m,
                    score=point[j],
                    near=group[j],
                    **templates[ix]._asdict(),
                )
            )
        book = origin_book[use]
        score, near, diverse, best, sha = wider.pair_grid(
            tmp, book, s, 0, b.SHARES, b.MODES
        )
        # 裁列后的 Tape 只能与同一张参数表配套使用。
        cut, dates, weights = rejected(tmp, s, priority.view(origin_book[idx]))
        for day, impact in zip(dates, weights, strict=True):
            missed.append(
                dict(
                    window=name,
                    buy=tmp.day[day],
                    symbol=a.names[tmp.code[day - 1]],
                    log=impact,
                )
            )
        without, near_del, _, _, drop_hash = wider.pair_grid(
            cut, book, s, 0, b.SHARES, b.MODES
        )
        both = np.minimum(near, near_del)
        counts.append(
            dict(
                window=name,
                first=tmp.day[s],
                last=tmp.day[-1],
                single=len(allrules),
                representatives=len(use),
                pairs=len(use) * (len(use) - 1) // 2 * 9,
                candidates=int((near > -1000).sum()),
                positive=int((near > 0).sum()),
                after=int((both > 0).sum()),
                **sha,
                **{"drop_" + key: v for key, v in drop_hash.items()},
            )
        )

        def save(found, desc, z=near, parent=score):
            sizing.emit(
                selected, templates, found, "separate", name, desc, parent, z, diverse
            )

        opposite = (left[:, None] & right[None, :]) | (right[:, None] & left[None, :])
        one = left | right
        # 只做互补分支时可能从无两只股票同时在手，另列放宽实际分散天数的对照。
        save(sizing.filtered(near, opposite), "pure")
        counts[-1]["opposite"] = int(np.triu(diverse & opposite, 1).sum())
        counts[-1]["pure"] = int(np.triu(opposite, 1).sum())
        for nm, mask in (
            ("opposite", opposite),
            ("branch", one[:, None] | one[None, :]),
            ("deep", deep[:, None] | deep[None, :]),
            ("funded", True),
        ):
            save(sizing.filtered(near, diverse & mask), nm)
        save(surface.top(near), "balanced")
        save(surface.top(both), "survive", both, np.minimum(score, without))
        save(sizing.filtered(both, diverse), "split", both, np.minimum(score, without))
        for c, tag in ((1, "peak_gain"), (3, "peak_sr")):
            save(tuple(map(int, best[best[:, c, 0].argmax(), c, 1:])), tag)
        if name == "reg":
            for other in ("long", "recent"):
                z, d = b.train(raw, other)
                center, smooth, *_ = wider.pair_grid(z, book, d, 0, b.SHARES, b.MODES)
                np.minimum(both, smooth, out=both)
            save(sizing.filtered(both, diverse), "span_split", both)
            save(surface.top(both), "span", both)
    return expanded, dict(
        sep_picks=pd.DataFrame(selected),
        sep_rules=pd.DataFrame(origins),
        sep_log=pd.DataFrame(counts),
        sep_removed=pd.DataFrame(missed),
    )


def choices(df):
    choices = sizing.unpack(df)
    opts = {"sep_" + k: v for (g, w, k), v in choices.items() if w == "reg"}
    for k in ("opposite", "pure", "deep", "balanced", "funded", "survive", "split"):
        series = {
            w: choices["separate", w, k]
            for w in b.EFFECTIVE
            if ("separate", w, k) in choices
        }
        if len(series) == len(b.EFFECTIVE):
            opts["sep_rolling_" + k] = b.rolling(series)
    return opts
