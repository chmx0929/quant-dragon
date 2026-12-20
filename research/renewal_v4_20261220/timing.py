"""只作锁定后反证。强制多一晚、静态到期与独立于当日强弱的随机期限对照。"""

from __future__ import annotations

import numpy as np
import pandas as pd
from numba import njit, prange

from research.rotation_v4_20261220.inputs import Feed

from . import account as a
from . import catalog, inputs
from . import common as c
from . import rules as r
from .inputs import DIRECT, FIRST

N = 8192
TAGS = ("M40", "M45", "P45", "N45")
MODES = ("matched", "joint_late", "hard")


def fixed(p, n):
    # 到期时只看固定的期限。保护、突破止损、分批、报价和两侧比例仍然生效。
    assert p.left.alt == -1 and p.left.scope == 2 and not p.right.style
    return p.change(left=dict(style=1, m=-101, h=-101, extra=n))


def decision(src, k, p, b, mode, out):
    from .pair import active

    _, g, _, raw = a.run(src, p, b, mode)
    z = raw[:, 0]
    lo = src.lo(b)
    for j in np.flatnonzero(z[:, 3] > 0):
        sig = int(z[j, 0] - 1)
        at = active(p, src, sig)
        base = (at.left.life, at.left.life_b)[src.t.leg[sig]]
        elapsed = lo + j - sig - base
        if (
            elapsed < 0
            or elapsed >= at.left.extra
            or (z[j, 21] and z[j, 21] <= lo + j + 1)
        ):
            continue

        # 强制到期或强制再留一晚。除当笔快侧期限外不变，替代路径到此前的持仓现金必须逐项相同。
        def force(n):
            q = c.override(p, src.days[sig], fixed(at, n), src.days[sig + 1])
            stat, d, _, book = a.run(src, q, b, mode)
            x = book[:, 0]
            np.testing.assert_array_equal(d.nav.iloc[: j + 1], g.nav.iloc[: j + 1])
            # G 在首个到期日登记上限，静态反事实没有这一字段。
            # 前史唯一允许不同的是该笔已登记的可用晚数，实际份额、资金、续持及指令必须完全相同。
            history0 = book[:j].copy()
            if at.left.style == 9 and elapsed:
                self_rows = raw[:j, 0, 0] == sig + 1
                assert np.all(history0[self_rows, 0, 30] == 0)
                history0[self_rows, 0, 30] = raw[:j, 0, 30][self_rows]
            np.testing.assert_array_equal(raw[:j], history0)
            assert x[j, 3] == z[j, 3]
            pos = x[:, 0] == sig + 1
            end = np.flatnonzero(pos & (x[:, 2] > 0))
            if not len(end):
                return None
            price = x[end[0], 2] / x[j, 26]
            assert len(end) == 1
            return (
                int(x[j, 32]),
                d.index[end[0]],
                price,
                np.log1p(stat.gain),
                d.buys.to_numpy(),
            )

        short = force(elapsed)
        long = force(elapsed + 1)
        if short is None or long is None or not long[0]:
            # 当晚已被保护、突破回撤等硬退出限制，或样本结束前没有两套卖价。
            continue
        assert not short[0]
        x = long[2] / short[2] - 1
        d = long[3] - short[3]
        sign = 1 if z[j, 32] else -1
        out["decisions"].append(
            dict(
                tag=k,
                start=b,
                mode=mode,
                day=g.index[j],
                signal=src.days[sig],
                leg=src.t.leg[sig],
                stock=src.names[src.t.code[sig]],
                elapsed=elapsed,
                yes=int(z[j, 32]),
                strength=z[j, 29],
                market=z[j, 31],
                if_exit=short[1],
                if_wait=long[1],
                same=long[1] == short[1],
                held=x,
                gap=d,
                matched=sign * x,
                account=sign * d,
                changes=np.count_nonzero(short[-1] != long[-1]),
            )
        )


def history(src, p, begin, end, maximum):
    # 所有买入，不限是否达到基准期限。训练分布只读截止日前已完全卖完的交易。
    _, g, _, raw = a.run(src, p, begin, end=end)
    if end:
        assert g.index.max() < end
    z = raw[:, 0]
    result = {0: [], 1: []}
    for n in z[z[:, 1] > 0, 0]:
        if not (z[z[:, 0] == n, 2] > 0).any():
            continue
        branch = src.t.leg[int(n) - 1]
        result[branch].append(int(z[z[:, 0] == n, 32].sum()))
    for seq in result.values():
        assert len(seq) > 0 and 0 <= min(seq) <= max(seq) <= maximum
    return result


@njit(cache=True, parallel=True)
def _model(t, signals, arms, weights, index, lo, hi, mode, lag, ev, stats):
    empty = np.empty((0, 0, 0))
    out = np.empty((0, 0))
    changes = np.empty(0)
    for i in prange(len(index)):
        a.trade(
            Feed(t, signals[0], signals[1], signals[2], signals[3], signals[4]),
            arms,
            weights,
            index[i],
            lo,
            hi,
            mode,
            lag,
            ev,
            stats[i],
            out,
            empty,
            empty,
            changes,
        )


def sample(src, b, dist, rng):
    # 给每个信号预置一个期限。漏掉的买单不会被重新抽样。
    idx = np.zeros((N, len(src.days)), np.int32)
    for branch, options in dist.items():
        pos = np.flatnonzero(
            (src.t.leg == branch) & (src.t.code >= 0) & (src.days >= b)
        )
        idx[:, pos] = rng.choice(options, (N, len(pos)))
    return idx


def distribution(stat, z, sub, detail, out, **info):
    if len(z) == 0:
        return
    d = pd.DataFrame(z, columns=a.NAMES)
    values = {}
    for k in ("gain", "win", "dd", "sharpe", "extended"):
        s = d[k].values
        values[k + "_med"] = np.median(s)
        values[k + "_lo"] = np.quantile(s, 0.05)
        values[k + "_hi"] = np.quantile(s, 0.95)
        values[k + "_below"] = np.mean(s < stat[k] - 1.0e-10)
        values[k + "_tie"] = np.mean(abs(s - stat[k]) <= 1.0e-10)
    out["placebo"].append(
        dict(
            **info,
            subset=sub,
            n=len(d),
            gain=stat.gain,
            sharpe=stat.sharpe,
            dd=stat.dd,
            extended=stat.extended,
            **values,
            **detail,
        )
    )


def run(data, extra=None):
    inputs.check()
    src = c.strict(data)
    plans = catalog.read() if extra is None else extra
    out = c.collection()
    for tag in TAGS if extra is None else plans:
        p = plans[tag]
        base = max((x for _, x in r.schedule(p)), key=lambda u: u.left.extra)
        # G 和 H 仅强弱评分及额外期限不同。改成固定 n 晚并忽略评分后，两腿行为相同。
        for _, q in r.schedule(p):
            assert fixed(q, 0).change(
                left=dict(hold=base.left.hold, step=base.left.step)
            ) == fixed(base, 0)
        static = [fixed(base, n) for n in range(base.left.extra + 1)]
        A = np.array([r.vector(q) for q in static])
        arms, weights = a.split(A)
        for b in (FIRST, DIRECT):
            for mode in MODES:
                decision(src, tag, p, b, mode, out)
                scores = a.many(src, A, b, mode)
                out["constants"].append(
                    pd.DataFrame(scores, columns=a.NAMES).assign(
                        tag=tag, start=b, mode=mode, extra=range(len(scores))
                    )
                )
            for label, begin, end in (("train", 20170101, 20230101), ("seen", b, None)):
                dist = history(src, p, begin, end, base.left.extra)
                rng = np.random.default_rng(201126 + b + int(label == "seen"))
                index = sample(src, b, dist, rng)
                for leg, seq in dist.items():
                    counts = np.bincount(seq, minlength=base.left.extra + 1)
                    out["distribution"].extend(
                        dict(tag=tag, start=b, basis=label, leg=leg, extra=j, n=count)
                        for j, count in enumerate(counts)
                    )
                for mode in MODES:
                    stat = a.run(src, p, b, mode)[0]
                    z = np.empty((N, len(a.NAMES)))
                    _model(
                        src.t,
                        src.feed[1:],
                        arms,
                        weights,
                        index,
                        src.lo(b),
                        len(src.days),
                        *a.mode_arg(mode),
                        a.faults(src.t),
                        z,
                    )
                    assert np.isfinite(z).all()
                    # 把随机第一组展开成账户日历，核验编译批跑的指数选取。
                    q = {0: static[0]}
                    for i in np.flatnonzero((src.days >= b) & (src.t.code >= 0)):
                        q[int(src.days[i])] = static[index[0, i]]
                    np.testing.assert_allclose(
                        z[0, : a.NSTAT], a.run(src, q, b, mode)[0], rtol=0, atol=1.0e-9
                    )
                    cols = dict(tag=tag, start=b, basis=label, mode=mode)
                    subset = abs(
                        z[:, a.NAMES.index("extended")] - stat.extended
                    ) <= max(2, 0.2 * stat.extended)
                    for typ, rows in (("all", z), ("similar", z[subset])):
                        distribution(
                            stat, rows, typ, dict(hits=subset.sum()), out, **cols
                        )
        print("逐晚与随机期限", tag, flush=True)
    raw = c.join(out)
    df = raw["decisions"]
    rows = []
    for key, g in df.groupby(["tag", "start", "mode", "yes"], sort=False):
        for name, t in (
            ("first", g[g.elapsed == 0]),
            ("later", g[g.elapsed > 0]),
            ("all", g),
        ):
            if not len(t):
                continue
            rows.append(
                dict(
                    zip(["tag", "start", "mode", "yes"], key, strict=True),
                    step=name,
                    n=len(t),
                    same=t.same.sum(),
                    trades=t.signal.nunique(),
                    changed=(t.changes > 0).sum(),
                    avg=t.held.mean(),
                    median=t.held.median(),
                    gain=t.gap.mean(),
                    up=(t.held > 1.0e-10).sum(),
                    flat=(abs(t.held) <= 1.0e-10).sum(),
                    ahead=(t.gap > 1.0e-10).sum(),
                    correct=(t.matched > 1.0e-10).sum(),
                    account=(t.account > 1.0e-10).sum(),
                    top=t.held.max(),
                    minus_best=t.held.sort_values().iloc[:-1].mean(),
                    minus_worst=t.held.sort_values().iloc[1:].mean(),
                )
            )
    raw["summary"] = pd.DataFrame(rows)
    return raw
