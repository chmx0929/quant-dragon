"""漏单后的连锁变化。以下是运营故障压力，不作为真实晨核回执或线上风控指示。"""

from __future__ import annotations

import numpy as np

from . import catalog, inputs, omission, pressure, storage
from . import common as c
from .inputs import DIRECT, FIRST

DRAWS = 4096
TAGS = (*inputs.OLD, "M40", "M45", "P45", "N45", "Peak", "C45")


def delay(src, b, k, p, bag):
    baseline, y, z, q = c.simulate(src, k, p, b)
    lo = src.lo(b)
    pos = np.flatnonzero(y.buys.to_numpy() > 0) + lo
    # 只在收盘有应成交证据但没有真正成交的日期上施加。其余不穿价的委托按原规则落空。
    for n in (0, 1, 2, 3, 5, 7, 10, "shadow"):
        rows = []
        for i in pos:
            j = i + 1
            if n == "shadow":
                # 每个早晨只看前一天的基准账。本次未成交的模拟股在昨日收盘仍占仓，才再暂停一个早晨。
                while j < len(src.days):
                    x = q[j - lo - 1]
                    if not np.any((x[:, 0] == i) & (x[:, 3] > 0)):
                        break
                    j += 1
            else:
                j = min(len(src.days), j + n)
            rows.append(np.arange(i, j))
        ev = np.zeros((len(pos), max(map(len, rows)), 3), np.int32)
        ev[:, :, 0] = -1
        ev[:, :, 2] = -1
        for j, w in enumerate(rows):
            ev[j, : len(w), 0] = w
        s = c.shocks(src, k, p, ev, start=b)
        bag["pause"].append(
            s[omission.FIELDS].assign(
                tag=k,
                start=b,
                method=str(n),
                miss=src.days[pos],
                length=[len(w) - 1 for w in rows],
                benefit=s.gain - baseline.gain,
            )
        )
        bag["bounds"].append(
            dict(
                tag=k,
                start=b,
                method=str(n),
                n=len(s),
                low=s.gain.min(),
                median=s.gain.median(),
                maxdd=s.dd.max(),
                dd95=s.dd.quantile(0.95),
                lowwin=s.win.min(),
                lowsr=s.sharpe.min(),
                moment=src.days[pos[s.dd.to_numpy().argmax()]],
            )
        )


def outage(src, b, plans, bag):
    # 相同交易日、相同故障施加给所有账。失误概率是假设，未作真实频率估计。
    rng = np.random.default_rng(71339 + b)
    lo = src.lo(b)
    u = rng.random((DRAWS, len(src.days) - lo))
    for prob in [5, 10, 20]:
        day = u < prob / 100
        for both in (False, True):
            known = day.copy()
            if not both:
                gates = np.zeros(len(src.days), bool)
                gates[omission.cards(src, b)] = True
                known &= gates[None, lo:]
            n = int(known.sum(axis=1).max())
            ev = np.zeros((DRAWS, n * (2 if both else 1), 3), np.int32)
            ev[:, :, 0] = -1
            ev[:, :, 2] = -1
            for i, m in enumerate(known):
                slots = np.flatnonzero(m) + lo
                ev[i, : len(slots), 0] = slots
                if both:
                    ev[i, n : n + len(slots), 0] = slots
                    ev[i, n : n + len(slots), 1] = 1
            results = {}
            for tag, p in plans.items():
                data = c.shocks(src, tag, p, ev, start=b)
                results[tag] = data[omission.FIELDS]
                info = dict(tag=tag, start=b, both=both, prob=prob, draws=len(data))
                bag["outages"].append(
                    dict(
                        **info,
                        gain=data.gain.median(),
                        low=data.gain.quantile(0.05),
                        hi=data.gain.quantile(0.95),
                        win=data.win.median(),
                        dd=data.dd.median(),
                        dd95=data.dd.quantile(0.95),
                        sharpe=data.sharpe.median(),
                        negative=(data.gain < 0).mean(),
                        above=(data.gain > results.get("L45_U", data).gain).mean()
                        if tag not in inputs.OLD
                        else np.nan,
                    )
                )
            for k in plans:
                if k in inputs.OLD:
                    continue
                for ref in ("v4", "L35", "L45_U", "J"):
                    a = results[k]
                    x = results[ref]
                    bag["compare"].append(
                        dict(
                            tag=k,
                            start=b,
                            both=both,
                            prob=prob,
                            ref=ref,
                            win=(a.win > x.win).mean(),
                            gain=(a.gain > x.gain).mean(),
                            dd=(a.dd < x.dd).mean(),
                            sharpe=(a.sharpe > x.sharpe).mean(),
                            both_up=((a.gain > x.gain) & (a.dd < x.dd)).mean(),
                            delta=(a.gain - x.gain).median(),
                        )
                    )


def account(src, b, plans, bag, raw, subset=("M40", "M45", "P45"), source="omission"):
    tail = storage.get(source, "tail")
    a = tail[
        (tail.start == b)
        & (tail.tag.isin([*subset, "L45_U"]))
        & (tail.criterion.isin(["low", "maxdd"]))
    ]
    scenarios = [("miss", s) for s in sorted(set(a.days.astype(str)))]
    late = next(t for kind, t, _, _ in pressure.extra(src, raw) if kind == "middle5")
    for k in (*subset, "L45_U", "v4"):
        p = plans[k]
        info = dict(start=b, tag=k)
        orig, g, ledger = c.details(src, k, p, raw, b)
        for key, dates in [*scenarios, ("middle5", "minutes")]:
            v = c.model(k).faults(src.t)
            if key == "miss":
                dts = [src.lo(int(v)) for v in dates.split()]
                v[dts, 0] = -1
                stat, y, u = c.details(src, k, p, raw, b, shock=v)
                np.testing.assert_array_equal(
                    y.nav.iloc[: min(dts) - src.lo(b)],
                    g.nav.iloc[: min(dts) - src.lo(b)],
                )
            else:
                stat, y, u = c.details(late, k, p, raw, b, "fiveKnown")
            details = dict(
                **info,
                scenario=dates,
                gain=stat.gain,
                dd=stat.dd,
                win=stat.win,
                base_gain=orig.gain,
            )
            deals = ledger["deals"]
            merged = deals.merge(
                u["deals"],
                on=["signal", "buy", "symbol"],
                how="outer",
                suffixes=("_old", "_new"),
                indicator=True,
            )
            if not merged.empty:
                lost = merged["_merge"] == "left_only"
                added = merged["_merge"] == "right_only"
                bag["shifts"].append(
                    dict(
                        **details,
                        lost=lost.sum(),
                        added=added.sum(),
                        loss=deals.growth.sum() - u["deals"].growth.sum(),
                        lost_log=merged.loc[lost, "growth_old"].sum(),
                        added_log=merged.loc[added, "growth_new"].sum(),
                    )
                )
                diff = merged[
                    lost
                    | added
                    | (merged.growth_old - merged.growth_new).abs().gt(1e-6)
                ].copy()
                if len(diff):
                    bag["trades"].append(
                        diff[
                            [
                                "signal",
                                "buy",
                                "symbol",
                                "sell_old",
                                "sell_new",
                                "ret_old",
                                "ret_new",
                                "growth_old",
                                "growth_new",
                                "_merge",
                            ]
                        ].assign(**info, scenario=dates)
                    )


def run(data, raw):
    inputs.check()
    src = c.strict(data)
    p = {**c.base(data), **catalog.read()}
    plans = {tag: p[tag] for tag in TAGS}
    bag = c.collection()
    for b in (FIRST, DIRECT):
        for k, v in plans.items():
            delay(src, b, k, v, bag)
        account(src, b, plans, bag, raw)
        outage(src, b, plans, bag)
        print("异常路径", b, flush=True)
    out = c.join(bag)
    z = out["pause"].query("method=='0'")
    single = storage.get("omission", "singles")
    h = z.merge(single.rename(columns={"buy": "miss"}), on=["tag", "start", "miss"])
    assert len(h) == len(z)
    np.testing.assert_allclose(h.gain_x, h.gain_y, atol=1e-9, rtol=0)
    return out
