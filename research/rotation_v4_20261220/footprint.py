"""固定策略，检查估价与首次穿价分钟是否相容。分钟回放不反馈给任何交易决策。"""

from __future__ import annotations

from collections import defaultdict
from types import SimpleNamespace

import numpy as np
import pandas as pd

from research.exit_v4_20261220 import accounts
from research.exit_v4_20261220 import evidence as previous

from . import (
    auctionproof,
    boundary,
    credible,
    evidence,
    finalists,
    inputs,
    ledger,
    minuteprice,
    oracle,
    storage,
)

TOL = 1e-8


def moment(v, buy, quote, px, opened):
    """返回首个严格穿价行和从该时刻起首个区间包含估价的行。竞价行记为 -1。"""
    assert v is not None and len(v) and np.all(v[1:, 0] > v[:-1, 0])
    if opened:
        assert (px < quote if buy else px > quote) and px == v[0, 1]
        return -1, -1
    crossed = v[:, 3] < quote if buy else v[:, 2] > quote
    assert crossed.any()
    i = int(np.argmax(crossed))
    eligible = (v[i:, 2] >= px) & (v[i:, 3] <= px)
    assert eligible.any(), ("价格无法和分钟区间相容", quote, px)
    return i, i + int(np.argmax(eligible))


def stamp(tickets, raw):
    details = []
    for t in tickets.itertuples():
        record = dict(
            day=t.day,
            signal=t.signal,
            symbol=t.symbol,
            wallet=t.wallet,
            side=t.action,
            part=t.part,
            why=t.why,
            quote=t.quote,
            px=t.px,
            opening=t.opening,
            direct=t.direct,
        )
        if t.px == 0:
            details.append(
                dict(**record, cross=0, compatible=0, lo=0, hi=0, bars=0, gap=0)
            )
            continue
        v = raw[f"{t.symbol}_{t.day}"]
        i, j = moment(v, t.action == "buy", t.quote, t.px, t.opening)
        lo, hi = (t.px, t.px) if i < 0 else (int(v[i, 3]), int(v[i, 2]))
        gap = max(lo - t.px, t.px - hi, 0)
        assert (i == j) == (gap == 0)
        details.append(
            dict(
                **record,
                cross=925 if i < 0 else int(v[i, 0]),
                compatible=925 if j < 0 else int(v[j, 0]),
                lo=lo,
                hi=hi,
                bars=j - i,
                gap=gap,
            )
        )
    return pd.DataFrame(details)


def minute_path(tape, raw, g, pieces, compatible):
    """两种时点的现金与市值轨迹。买入先从昨收现金扣减，持仓按复权份额对应原价。"""
    prev = g.cash.shift(fill_value=1)
    close_peak = worst_peak = 1.0
    mean_dd = worst_dd = 0.0
    out = []
    groups = {k: f for k, f in pieces.groupby("day")}
    for day, x in g.iterrows():
        if day not in groups:
            assert abs(prev.loc[day] - x.nav) < TOL and abs(x.cash - x.nav) < TOL
            continue
        group = groups[day]
        entries = list(group.itertuples())
        paths = [raw[f"{t.symbol}_{day}"] for t in entries]
        clock = np.unique(np.concatenate([v[:, 0] for v in paths]))
        cash = np.full(len(clock), prev.loc[day])
        total = np.full((len(clock), 3), prev.loc[day])
        used = 0.0
        for t, v in zip(entries, paths, strict=True):
            rate = t.units * tape.bars[tape.day.searchsorted(day), t.c, 7] * 0.01
            vol = v[:, 2:5].astype(float) * rate
            if t.buy or t.sell:
                i, j = moment(v, t.buy, t.quote, t.px, t.opening)
                k = max(0, j if compatible else i)
                a = t.px * rate
                # 第一个可能时刻前，买单仍是现金，卖单仍是股票。成交后买款不再可用。
                events = (
                    clock >= v[k, 0] if not t.opening else np.ones(len(clock), bool)
                )
                if t.buy:
                    used += a
                    cash[events] -= a
                    vol[:k, :] = a
                    vol[k, 0] = max(a, vol[k, 0])
                    vol[k, 1] = min(a, vol[k, 1])
                    vol -= a
                else:
                    cash[events] += a
                    vol[k:, :] = a
                    if not t.opening:
                        vol[k, 0] = max(a, v[k, 2] * rate)
                        vol[k, 1] = min(a, v[k, 3] * rate)
            # 无量分钟只将上一次收盘向前延续。盘初尚无价格的旧仓按昨收保留。
            at = np.searchsorted(v[:, 0], clock, side="right") - 1
            block = vol[np.maximum(at, 0)]
            absent = (at >= 0) & (v[np.maximum(at, 0), 0] != clock)
            block[absent] = block[absent, 2, None]
            block[at < 0] = t.start_value
            if t.opening and t.sell:
                block[at < 0] = a
            total += block
        assert abs(used - x.used) < TOL and prev.loc[day] + TOL >= used
        assert cash.min() > -TOL and abs(cash[-1] - x.cash) < TOL
        assert abs(total[-1, 2] - x.nav) < TOL
        peak = np.maximum.accumulate(np.maximum(close_peak, total[:, 2]))
        bad = np.maximum.accumulate(np.maximum(worst_peak, total[:, 0]))
        m = 1 - total[:, 2] / peak
        d = 1 - total[:, 1] / bad
        exposure = 1 - cash / total[:, 2]
        assert exposure.min() >= -TOL and exposure.max() <= 1 + TOL
        close_peak = peak[-1]
        worst_peak = bad[-1]
        mean_dd = max(mean_dd, m.max())
        worst_dd = max(worst_dd, d.max())
        out.append(
            dict(
                day=day,
                minute=m.max(),
                minute_time=clock[np.argmax(m)],
                adverse=d.max(),
                adverse_time=clock[np.argmax(d)],
                gross=exposure.max(),
                gross_time=clock[np.argmax(exposure)],
                pre=prev.loc[day],
                minimum=cash.min(),
                buy=used,
                remain=prev.loc[day] - used,
                end=x.nav,
            )
        )
    assert g.dd.max() <= mean_dd + TOL and mean_dd <= worst_dd + TOL
    return pd.DataFrame(out)


def compare_days(timing, sw, path):
    result = []
    for item in sw.itertuples():
        s = timing[
            (timing.wallet == item.wallet) & (timing.day == item.day) & (timing.px > 0)
        ]
        new = s[(s.side == "buy") & (s.signal == item.signal)]
        old = s[(s.side == "sell") & (s.signal == item.held)]
        assert len(new) == 1 and len(old) == item.old_filled and len(old)
        a = new.iloc[0]
        x = path.loc[item.day]
        result.append(
            dict(
                day=item.day,
                signal=item.signal,
                original=item.held,
                prior=item.old_symbol,
                new=item.new_symbol,
                why=item.reason,
                fraction=item.fraction,
                old_cross=old.cross.max(),
                old_last=old.compatible.max(),
                new_cross=a.cross,
                new_time=a.compatible,
                cash=item.money,
                freeze=item.freeze,
                used=item.weight,
                left=item.old_carry,
                max_gross=x.gross,
                at=x.gross_time,
                old_orders=len(old),
            )
        )
    return pd.DataFrame(result)


def inspect(src, p, raw, mode, start):
    stat, g, d = ledger.details(src, p, raw, mode=mode, start=start)
    verify = oracle.verify(src, p, raw, mode=mode, start=start)
    standard = ledger.intraday(src, raw, g, d)
    assert standard["no_minute"] == 0
    a = ledger.resource(src.t, src.names, raw)
    lines = previous.pieces(SimpleNamespace(a=a, t=src.t), g, d["marks"], d["orders"])
    t = stamp(d["orders"], raw)
    x = minute_path(src.t, raw, g, lines, False)
    y = minute_path(src.t, raw, g, lines, True)
    np.testing.assert_allclose(
        [x.minute.max(), x.adverse.max()],
        [standard["minute_dd"], standard["worst_dd"]],
        atol=TOL,
    )
    np.testing.assert_allclose(x.end, y.end, atol=TOL)
    fills = t[t.px > 0]
    absent = fills[fills.gap > 0]
    dd = dict(
        days=len(g),
        active=standard["days"],
        missing=standard["no_minute"],
        count=len(fills),
        openings=int(fills.opening.sum()),
        regular=(~fills.opening).sum(),
        incompatible=len(absent),
        bad_buys=int((absent.side == "buy").sum()),
        bad_sales=int((absent.side == "sell").sum()),
        late=(fills.compatible > 1130).sum(),
        cross_late=(fills.cross > 1130).sum(),
        post=(absent.day >= inputs.DIRECT).sum(),
        mean_lag=absent.bars.mean() if len(absent) else 0,
        longest=fills.bars.max(),
        minute=x.minute.max(),
        bound=x.adverse.max(),
        compatible=y.minute.max(),
        adverse=y.adverse.max(),
        worst_day=y.loc[y.adverse.idxmax(), "day"],
        max_gross=y.gross.max(),
        max_held=g.gross.max(),
        lowest=y.remain.min(),
        gain=stat.gain,
        win=stat.win,
        n=int(stat.n),
        dd=stat.dd,
        sharpe=stat.sharpe,
    )
    sw = compare_days(t, evidence.swaps(src, g, d), y.set_index("day"))
    return dict(
        summary=pd.DataFrame([dd]),
        checks=pd.DataFrame([verify]),
        swaps=sw,
        orders=t,
        trajectory=y,
        risk=pd.DataFrame(accounts.risk(g, verify=True)),
    )


def run(data, raw):
    models, extra = boundary.make(data)
    q = {**models, **extra}
    strict = credible.strict(data)
    # 此口径彻底撤去竞价标志，连记录成交来源也不能沿用它。
    minute = auctionproof.quotes(minuteprice.prepared(data, raw))[1]["none"]
    reference = finalists.book("annual").query("year==0").set_index(["source", "tag"])
    initial = (
        storage.get("minuteprice", "annual")
        .query("year==0 and proof=='none'")
        .set_index("tag")
    )
    recent = (
        storage.get("auctionproof", "recent")
        .query("year==0 and mode=='direct'")
        .set_index("tag")
    )
    notes = defaultdict(list)
    for source, sample, mode, start in (
        ("main", data, "matched", inputs.FIRST),
        ("strict", strict, "matched", inputs.FIRST),
        ("first_only", minute, "first_only", inputs.FIRST),
        ("recent", strict, "matched", inputs.DIRECT),
    ):
        for k in finalists.KEYS:
            t = inspect(sample, q[k], raw, mode, start)
            a = t["summary"].iloc[0]
            if source in ("strict", "main"):
                v = reference.loc[source, k]
            elif k not in extra:
                v = (initial if source == "first_only" else recent).loc[k]
            else:
                v = None
            if v is not None:
                for key in ("n", "gain", "dd", "win", "sharpe"):
                    np.testing.assert_allclose(a[key], v[key], atol=TOL)
            for name, f in t.items():
                if len(f):
                    notes[name].append(f.assign(tag=k, source=source))
        print("估值分钟核验", source, flush=True)
    return {k: pd.concat(v, ignore_index=True) for k, v in notes.items()}
