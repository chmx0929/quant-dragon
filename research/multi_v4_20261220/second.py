"""同一晚分给前两名的独立反证。首名先通过原闸门，次名也独立复核，不递补。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from research.auction_v4_20261219.exposure import scale

from .engine import sim
from .metrics import years
from .rules import REF
from .universe import MAIN, G, R, Source, Tape, panel, proofs


def candidate(a, p):
    t = a.tape
    cs = np.full(len(t.day), -1, np.int32)
    obs = []
    for i in np.flatnonzero(t.code >= 0):
        part = panel.cfg.LEADER if t.leg[i] == 0 else panel.cfg.BREAKOUT
        candidates = p.eligible[i].copy()
        main = panel.model.rank(p.f[i], candidates, part)[0]
        assert main >= 0 and a.names[t.code[i]] == p.codes[main]
        candidates[main] = False
        sec = panel.model.rank(p.f[i], candidates, part)[0]
        passed = sec >= 0 and (t.leg[i] == 1 or p.f[i, sec, 12] >= 5.0)
        if passed:
            cs[i] = sec
        obs.append(
            dict(
                day=t.day[i],
                main=p.codes[main],
                second=p.codes[sec] if sec >= 0 else "",
                passed=passed,
                leg=t.leg[i],
            )
        )
    unique = np.unique(cs[cs >= 0])
    bars = np.ascontiguousarray(p.bars(np.arange(len(cs))[:, None], unique[None, :]))
    cols = np.where(cs >= 0, unique.searchsorted(cs), -1).astype("i4")
    out = np.zeros_like(t.budget[:, :9])
    for k, (length, base, slope) in enumerate(
        ((14, 4, 0.0), (14, 4, 0.5), (10, 3, 0.75), (5, 2.5, 0.75))
    ):
        raw = np.ones(len(cols))
        for i in np.flatnonzero(cols >= 0):
            if i + 1 < length:
                continue
            x = bars[i - length + 1 : i + 1, cols[i], :5]
            if x.min() <= 0:
                continue
            ref, op, hi, lo, cl = x.T
            val = ((np.maximum(hi, ref) - np.minimum(lo, ref)) / ref * 100.0).mean()
            raw[i] = min(1.25, 1 + slope * (np.clip(val / base, 0.5, 1.5) - 1))
        for h in range(5):
            action = (
                a.meta.S_cut.to_numpy()
                if h == 4
                else t.weak
                if h == 0
                else np.zeros(len(cols), bool)
            )
            out[h, k] = np.where(
                (cols >= 0) & (t.budget[h, k] > 0),
                scale(scale(raw) * np.where(action, 0.5, 1.0)),
                0.0,
            )
    b = Tape(
        t.day,
        cols,
        t.leg,
        t.calm,
        t.weak,
        t.skip,
        out,
        np.ones((2, *bars.shape[:2])),
        bars,
        np.empty((0, 0, 0), np.int32),
    )
    dep, log, raw = proofs(p, b, p.codes[unique], cap=12)
    return Source(b._replace(depth=dep), p.codes[unique], pd.DataFrame(obs), log, raw)


def schedules(a, b, r, origin, mode):
    # 初始两腿各自按原计划回放。每次只修正时间最早的冲突日，且只读当晚是否还有持仓。
    before = a.budget[:, :9].copy()
    after = b.budget.copy()
    for _ in range(len(a.day)):
        x, _ = sim(a._replace(budget=before), r, origin, mode)
        y, _ = sim(b._replace(budget=after), r, origin, mode)
        at = np.flatnonzero(
            ((x.orders > 0) & (y.held > 0)) | ((y.orders > 0) & (x.orders == 0))
        )
        if len(at) == 0:
            assert np.all(x.orders + y.held <= 1) and np.all(y.orders <= x.orders)
            return x, y
        i = a.day.searchsorted(x.index[at[0]])
        assert before[r.gate, r.weight, i] > 0
        before[:, :, i] = 0.0
        after[:, :, i] = 0.0
    raise ValueError("价格日历冲突未解决")


def merge(x, y, rate):
    """仅在完全空仓、两份委托都发出时分配预算。旧交易全部结束前锁定本批资本权重。"""
    ix = x.index
    out = x.copy()
    for c in ["sold", "won", "held", "orders", "bought", "delayed", "trigger"]:
        out[c] = x[c] + y[c]
    out["added"] = y.bought
    out["additional"] = y.orders
    out["verdict"] = 0.0
    out["maxcorr"] = 0.0
    caps = np.ones(len(x))
    sec = np.zeros(len(x))
    start = 1.0
    left = x.nav.to_numpy()
    right = y.nav.to_numpy()
    for i in np.flatnonzero(x.orders):
        assert x.held.iloc[i] == y.held.iloc[i] == 0
        start = caps[i] * left[i] + sec[i] * right[i]
        w = rate * y.orders.iloc[i]
        caps[i:] = start * (1 - w) / left[i]
        sec[i:] = start * w / right[i]
    for c in ["nav", "cash", "current"]:
        out[c] = x[c] * caps + y[c] * sec
    for c in ["release", "used"]:
        out[c] = x[c] * np.r_[1.0, caps[:-1]] + y[c] * np.r_[0.0, sec[:-1]]
    out["fraction"] = (x.fraction * x.nav * caps + y.fraction * y.nav * sec) / out.nav
    out["gross"] = 1 - out.cash / out.nav
    out["dd"] = 1 - out.nav / out.nav.cummax().clip(lower=1.0)
    out["worst"] = out.nav / out.nav.shift(fill_value=1) - 1
    assert np.all(out.used <= out.cash.shift(fill_value=1) + 1.0e-10)
    np.testing.assert_allclose(
        out.cash, 1 + (out.release - out.used).cumsum(), atol=1.0e-9
    )
    np.testing.assert_allclose(out.held, (out.bought - out.sold).cumsum())
    assert out.index.equals(ix)
    return out


def run(a, b):
    turns = []
    annual = []
    for k, r in REF.items():
        for s in (G, MAIN, R):
            for mode in ("matched", "direct", "five"):
                x, y = schedules(a.tape, b.tape, r, s, mode)
                for rate in (0.25, 0.50, 0.75):
                    z = merge(x, y, rate)
                    annual.extend(
                        dict(origin=s, mode=mode, tag=k, rate=rate, **row)
                        for row in years(z)
                    )
                turns.append(
                    dict(
                        origin=s,
                        mode=mode,
                        tag=k,
                        first_n=x.sold.sum(),
                        first_w=x.won.sum(),
                        second_n=y.sold.sum(),
                        second_w=y.won.sum(),
                        both=(x.bought * y.bought).sum(),
                        first=x.nav.iloc[-1] - 1,
                        second=y.nav.iloc[-1] - 1,
                    )
                )
    return dict(
        second_names=b.meta,
        second_source=b.audit,
        second=pd.DataFrame(annual),
        second_pair=pd.DataFrame(turns),
    )
