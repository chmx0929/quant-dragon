"""以整条后续交易路径重放代表性变化，收益和风险不能从交易账面直接相减。"""

from __future__ import annotations

from itertools import combinations

import numpy as np
import pandas as pd

from .. import ablate, account, omission, pair, rules
from .. import common as c
from ..inputs import DIRECT, OLD
from . import library as lib


def adjust(p, component):
    if component == "even":
        return ablate.even(p)
    if component == "renew":
        return ablate.off(p)
    if component == "split":
        return ablate.whole(p)
    if component == "independent":
        return p.change(right=dict(method=4, first=p.right.life))
    if component == "no_lift":
        return p.change(left=dict(lift=0), right=dict(lift=0))
    if component == "original_bid":
        return p.change(left=dict(lead=50, br=0), right=dict(lead=50, br=0))
    if component == "no_defense":
        return p.change(left=dict(protect=0))
    raise ValueError(component)


def customize(s, p, ids, kind):
    v = p
    for i in ids:
        rule = pair.active(p, s, i)
        v = c.override(v, s.days[i], adjust(rule, kind), s.days[i + 1])
    return v


def changes(k, s, p, b, out):
    ablate.single(s, k, p, b, out)
    original, y, _, lots = account.run(s, p, b)
    base = np.log1p(original.gain)
    signals = np.flatnonzero((s.t.code >= 0) & (s.days >= b) & (s.days < s.days[-1]))
    # 逐一改信号日的资金分配、是否续持、是否分批。每次只改一张计划及其旧仓的后续规则。
    for kind in (
        "even",
        "renew",
        "split",
        "independent",
        "no_lift",
        "original_bid",
        "no_defense",
    ):
        replacement = c.reprice(p, lambda z: adjust(z, kind))
        alt = account.run(s, replacement, b)[0]
        info = dict(tag=k, start=b, component=kind)
        out["components"].append(
            dict(
                **info,
                base=original.gain,
                log_delta=base - np.log1p(alt.gain),
                **alt.to_dict(),
            )
        )
        if kind not in ("even", "renew", "split", "independent"):
            continue
        items = []
        # 这些变更都不会使原本没有成交的持仓获得新的旧仓规则。调拨仍检查每个有效首名。
        if kind == "even":
            seq = signals
        elif kind == "renew":
            x = lots[:, 0]
            seq = np.unique(x[x[:, 32] > 0, 0].astype(int) - 1)
        else:
            x = lots[:, 2]
            seq = np.unique(x[x[:, 1] > 0, 0].astype(int) - 1)
        for i in seq:
            q = customize(s, p, [i], kind)
            st, t, *_ = account.run(s, q, b)
            ix = s.lo(s.days[i]) - s.lo(b) + 1
            np.testing.assert_allclose(
                y.nav.iloc[:ix], t.nav.iloc[:ix], atol=1e-11, rtol=0
            )
            change = base - np.log1p(st.gain)
            if abs(change) < 1e-12 and abs(original.dd - st.dd) < 1e-12:
                continue
            items.append((int(i), change))
            out["one"].append(
                dict(
                    **info,
                    signal=s.days[i],
                    buy=s.days[i + 1],
                    symbol=s.names[s.t.code[i]],
                    base=original.gain,
                    result=st.gain,
                    dd=st.dd,
                    win=st.win,
                    log_delta=change,
                    changed=int(np.sum(t.buys != y.buys)),
                )
            )
        ids = sorted(items, key=lambda a: -a[1])
        for n in (1, 2, 3, 5):
            most = [i for i, u in ids if u > 1e-12][:n]
            if len(most) < n:
                continue
            st = account.run(s, customize(s, p, most, kind), b)[0]
            out["several"].append(
                dict(
                    **info,
                    n_top=n,
                    days=" ".join(map(str, s.days[most])),
                    symbols=" ".join(s.names[s.t.code[i]] for i in most),
                    base=original.gain,
                    result=st.gain,
                    win=st.win,
                    dd=st.dd,
                    sharpe=st.sharpe,
                    log_delta=base - np.log1p(st.gain),
                )
            )
        if kind in ("even", "renew", "independent"):
            # 对全部有正或负影响的事件同时枚举两项失效，包含影响方向相反的组合。
            best = None
            for left, right in combinations(ids, 2):
                group = [left[0], right[0]]
                st = account.run(s, customize(s, p, group, kind), b)[0]
                if best is None or st.gain < best["result"]:
                    best = dict(
                        **info,
                        days=" ".join(map(str, s.days[group])),
                        symbols=" ".join(s.names[s.t.code[i]] for i in group),
                        base=original.gain,
                        result=st.gain,
                        dd=st.dd,
                        win=st.win,
                        log_delta=base - np.log1p(st.gain),
                        events=len(ids),
                    )
            if best:
                out["worst_two"].append(best)


def variants(k, s, p, b, out):
    rows = {}
    for _, v in rules.schedule(p):
        if v not in rows:
            rows[v] = dict(ablate.variants(v))
    for name in next(iter(rows.values())):
        new = c.reprice(p, lambda q: rows[q][name])
        stat = account.run(s, new, b)[0]
        out["alternates"].append(dict(tag=k, start=b, option=name, **stat.to_dict()))


def omitted(src, b, plans, deals, out):
    # 这里用原市况列。只有入选方案全部没有引用自定义 M1 均值时才允许合并执行。
    for k, p in plans.items():
        if k not in OLD:
            assert all(
                max(q.left.market, q.right.market, q.funds.market) < 9
                for _, q in rules.schedule(p)
            )
    omission.groups(src, b, plans, deals, out)
    for degree in (1, 2, 3):
        event = omission.rows(omission.cards(src, b), degree)
        cases = event[:, :, 0]
        benches = {}
        for k, p in plans.items():
            values = omission.run_all(src, k, p, event, b)
            v = values[:, 0]
            base = c.stats(src, k, p, b)
            changed = abs(v - base.gain) > 1e-9
            at = int(v.argmin())
            key = dict(tag=k, start=b, degree=degree)
            out["missing"].append(
                dict(
                    **key,
                    cases=len(cases),
                    base=base.gain,
                    changed=int(changed.sum()),
                    low=v.min(),
                    dd_max=values[:, 1].max(),
                    log_delta=np.log1p(base.gain) - np.log1p(v.min()),
                    q05=np.quantile(v, 0.05),
                    q50=np.median(v),
                    days=" ".join(map(str, src.days[cases[at]])),
                )
            )
            if degree == 1:
                idx = cases[:, 0]
                out["singles"].append(
                    pd.DataFrame(values, columns=omission.FIELDS).assign(
                        tag=k,
                        start=b,
                        signal=src.days[idx - 1],
                        day=src.days[idx],
                        symbol=src.names[src.t.code[idx - 1]],
                        loss=np.log1p(base.gain) - np.log1p(v),
                    )
                )
            if k in lib.BENCH:
                benches[k] = (base, values, changed)
            for j, (old, a, delta) in benches.items():
                if j == k:
                    continue
                diff = v - a[:, 0]
                use = changed | delta
                assert use.any()
                t = diff.argmin()
                out["paired"].append(
                    dict(
                        **key,
                        ref=j,
                        cases=len(diff),
                        affected=int(use.sum()),
                        above=(diff > 1e-9).mean(),
                        above_changed=(diff[use] > 1e-9).mean(),
                        below_changed=(diff[use] < -1e-9).mean(),
                        above_alone=(v[changed] > old.gain + 1e-9).mean(),
                        sr_more=(values[use, 4] > a[use, 4] + 1e-9).mean(),
                        dd_less=(values[use, 1] < a[use, 1] - 1e-9).mean(),
                        min_gap=diff.min(),
                        days=" ".join(map(str, src.days[cases[t]])),
                    )
                )
        print("漏单", b, degree, len(cases), flush=True)


def run(data, config, deals):
    src = c.strict(data)
    out = c.collection()
    d = deals.assign(sample=np.where(deals.start == DIRECT, "recent", "strict"))
    for b in lib.CUTS:
        plans = lib.dictionary(src, config)
        # 把全部对照排在前面以复用同一漏单组合。新组合与原市况版本逐项核对。
        plans = {**{k: plans[k] for k in lib.BENCH}, **plans}
        for k, s, p in lib.books(src, config):
            if k in OLD:
                continue
            np.testing.assert_allclose(
                c.stats(s, k, p, b), c.stats(src, k, p, b), atol=1e-11, rtol=0
            )
            changes(k, s, p, b, out)
            variants(k, s, p, b, out)
        print("续持、调拨、分批", b, flush=True)
        omitted(src, b, plans, d, out)
    return c.join(out)
