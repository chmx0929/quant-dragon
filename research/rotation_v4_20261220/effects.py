"""每种反事实都重新结算。特定日期仅用于检查成交失败或归因，不是实时可用的过滤条件。"""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pandas as pd

from . import batch, catalog, storage, stress
from . import engine as e


def attr(data, z):
    """按买入信号和两侧分组，所有交易贡献精确加总到对数净值。"""
    s, g, _, log = z
    idx = log[:, :, 0].astype(int) - 1
    out = np.zeros((len(data.days), 2))
    for k in range(4):
        loc = idx[:, k] >= 0
        np.add.at(out[:, k // 2], idx[loc, k], log[loc, k, 28])
    np.testing.assert_allclose(out.sum(), np.log1p(s.gain), atol=1e-10)
    return out


def one_position(data, p, s, j, **kw):
    """只改变这一张已知原始计划的参数。余下时点恢复原策略，待卖义务不能用新参数覆盖。"""
    assert not isinstance(p, dict) and data.days[s + 1] > data.days[s]
    name = "left" if j == 0 else "right"
    alt = replace(p, **{name: getattr(p, name)._replace(**kw)})
    return {0: p, int(data.days[s]): alt, int(data.days[s + 1]): p}


def sources(data, k, p, frame):
    if not len(frame) or isinstance(p, dict):
        return []
    base = e.run(data, p)
    original = attr(data, base)
    rows = []
    for x in frame.itertuples():
        i = data.lo(x.signal)
        j = x.wallet
        a = data.lo(x.held)
        q = i + 1
        assert data.days[q] == x.day and a < i
        for label in (
            "swap",
            "sell_old",
            "sell_all",
            "both_fail",
            "no_candidate",
            "no_renew",
        ):
            alt = p
            mask = e.faults(data.t)
            if label in ("swap", "both_fail"):
                mask[i, 7] = 1
            if label in ("sell_old", "both_fail"):
                mask[a, 8] = q + 1
            if label == "sell_all":
                mask[q, 1] = -1
            if label == "no_candidate":
                alt = one_position(data, p, a, j, style=3)
            if label == "no_renew":
                alt = one_position(data, p, a, j, extra=0)
            counter = e.run(data, alt, shock=mask)
            z, g, bb, ll = counter
            gap = original - attr(data, counter)
            value = np.log1p(base[0].gain) - np.log1p(z.gain)
            before = gap[:a].sum()
            np.testing.assert_allclose(
                g.nav.loc[: x.held], base[1].nav.loc[: x.held], atol=1e-10
            )
            n = int(q - data.lo())
            old = ll[n, 2 * j : 2 * j + 2]
            release = old[old[:, 0] == a + 1, 2].sum()
            paid = old[old[:, 0] == i + 1, 1].sum()
            if label in ("swap", "both_fail"):
                assert paid == 0
            if label in ("sell_old", "both_fail", "sell_all"):
                assert release == 0
            cash = bb[n - 1, j, 0]
            assert paid < cash + 1e-9
            rows.append(
                dict(
                    tag=k,
                    signal=x.signal,
                    wallet=j,
                    buy=x.day,
                    symbol=x.new_symbol,
                    held=x.held,
                    old_symbol=x.old_symbol,
                    kind=label,
                    cash=cash,
                    paid=paid,
                    received=release,
                    missed=base[0].gain - z.gain,
                    value=value,
                    incoming=gap[i, j],
                    other=gap[i, 1 - j],
                    previous=gap[a].sum(),
                    overlap=before,
                    chain=gap.sum() - gap[i].sum() - gap[a].sum() - before,
                    intrinsic=original[i, j],
                    **z[stress.CUT].to_dict(),
                )
            )
    return rows


def triggers(data, k, p, states):
    """撤去一个旧仓的续持、保护等能力，保留其它股票的相同规则。"""
    if isinstance(p, dict):
        return []
    out = []
    base = e.run(data, p)
    full = attr(data, base)
    for (signal, j), v in states.groupby(["signal", "wallet"]):
        s = data.lo(signal)
        conditions = set(v.why0) | set(v.why1)
        if v.extended.sum() == 0 and not conditions.intersection(
            ("old_signal", "protect", "replace", "weak", "old_price")
        ):
            continue
        test = {}
        if v.extended.sum() > 0:
            test["extension"] = dict(extra=0)
        if "protect" in conditions:
            test["protect"] = dict(protect=0)
        if "weak" in conditions or "replace" in conditions:
            test["early"] = dict(style=3)
        if "old_signal" in conditions or "old_price" in conditions:
            test["slow"] = dict(fallback=0)
        for name, updates in test.items():
            plan = one_position(data, p, s, j, **updates)
            counter = e.run(data, plan)
            z = counter[0]
            diff = full - attr(data, counter)
            # 更早买入但到该日仍持有的另一笔，其后续退出也可能随路径改变。
            np.testing.assert_allclose(
                counter[1].nav.loc[:signal], base[1].nav.loc[:signal], atol=1e-10
            )
            out.append(
                dict(
                    tag=k,
                    wallet=j,
                    signal=signal,
                    buy=data.days[s + 1],
                    symbol=v.symbol.iloc[0],
                    kind=name,
                    extension=v.extended.sum(),
                    value=diff.sum(),
                    held=diff[s, j],
                    same=diff[s, 1 - j],
                    overlap=diff[:s].sum(),
                    chain=diff[s + 1 :].sum(),
                    missed=base[0].gain - z.gain,
                    **z[stress.CUT].to_dict(),
                )
            )
    return out


def common(data, plans):
    # 同时撤销该公司在研究段全部买单，或撤销整月全部买单。空闲时也取消，避免路径变化绕回到同一时簇。
    ix = stress.signals(data)
    days = data.days[ix + 1]
    symbols = data.names[data.t.code[ix]]
    acts = []
    for key, vals in (
        ("issuer", symbols),
        ("month", days // 100),
        ("year", days // 10000),
    ):
        for v in np.unique(vals):
            acts.append((key, str(v), ix[vals == v] + 1))
    sels = storage.get("evidence", "switches")
    sub = sels[(sels.tag == "H10") & (sels["mode"] == "matched")]
    for key, mask in (
        ("swap_months", np.isin(days // 100, sub.day // 100)),
        ("swap_symbols", np.isin(symbols, sub.new_symbol)),
        ("swap_dates", np.isin(days, sub.day)),
        ("extra_dates", np.isin(days, sub[sub.other.eq(0)].day)),
        ("shared_dates", np.isin(days, sub[sub.other.eq(1)].day)),
    ):
        acts.append(("groups", key, ix[mask] + 1))
    size = max(len(v) for _, _, v in acts)
    arr = np.full((len(acts), size, 3), -1, np.int32)
    for j, (_, _, days) in enumerate(acts):
        arr[j, : len(days), 0] = days
        arr[j, : len(days), 1] = 0
    info = pd.DataFrame([dict(kind=k, group=z, hits=len(v)) for k, z, v in acts])
    tables = []
    for k, p in plans.items():
        z = batch.shocks(data, p, arr)
        tables.append(pd.concat([info, z[stress.CUT]], axis=1).assign(tag=k))
    return pd.concat(tables, ignore_index=True)


def combined(data, plans):
    """停止全体换单和仅停止原先部分日期的同步单都保留卖单。只撤某月的换入时允许另一侧普通买入。"""
    days = data.days
    candidates = stress.signals(data)
    masks = [("none", np.ones(len(days), bool))]
    for month in np.unique(days[candidates + 1] // 100):
        masks.append((str(month), days // 100 == month))
    for symbol in np.unique(data.t.code[candidates]):
        masks.append((str(data.names[symbol]), np.r_[-1, data.t.code[:-1]] == symbol))
    records = []
    for k, p in plans.items():
        base = e.run(data, p)
        original = attr(data, base)
        links = base[1]
        if links.swap_orders.sum() == 0:
            continue
        for key, mask in masks:
            if not np.any(mask[data.lo() + 1 :] & (links.swap_orders.values[:-1] > 0)):
                continue
            fault = e.faults(data.t)
            fault[mask, 3] = 1
            cur = e.run(data, p, shock=fault)
            values = original - attr(data, cur)
            where = mask[1:]
            records.append(
                dict(
                    tag=k,
                    group=key,
                    total=values.sum(),
                    same_day=values[:-1][where].sum(),
                    chain=values[:-1][~where].sum(),
                    missed=base[0].gain - cur[0].gain,
                    **cur[0][stress.CUT].to_dict(),
                )
            )
    return pd.DataFrame(records)


def run(data):
    plans = catalog.from_archive(catalog.DEEP)
    smaller = {k: plans[k] for k in catalog.EXTRA}
    tickets = storage.get("evidence", "switches")
    states = storage.get("evidence", "states")
    out = []
    events = []
    for k, p in plans.items():
        x = tickets[(tickets.tag == k) & (tickets["mode"] == "matched")]
        z = states[(states.tag == k) & (states["mode"] == "matched")]
        out.extend(sources(data, k, p, x))
        events.extend(triggers(data, k, p, z))
    return dict(
        interrupt=pd.DataFrame(out),
        one=pd.DataFrame(events),
        common=common(data, plans),
        cluster=combined(data, plans),
        omit=stress.omit(data, plans),
        single=pd.concat(
            [stress.single(data, p, k) for k, p in smaller.items()], ignore_index=True
        ),
    )
