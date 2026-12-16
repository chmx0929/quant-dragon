"""把历史研究的日线买点接到当前行情群和单仓账户。所有形态均在信号日收盘锁定。"""

from copy import copy
from itertools import product

import numpy as np
import pandas as pd

from research.p01.roles import policy
from . import audit, design, events, technical_universe as universe
from .settings import OUT, check, require, csv

PCTS = (5.5, 6.0, 6.5)
VOLS = (1.1, 1.2, 1.3)
TOPS = (9.5, 10.5)
FRONTIER = (
    PCTS,
    VOLS,
    (0.75, 0.95, 1.15),
    (0.75, 1.0, 1.25),
    (30, 35, 40, 45, 50),
    (2.0, 2.5, 3.0, 3.5, 4.0),
    (30, 35, 40),
)
LABELS = {
    "B": "线上突破形态",
    "B01": "仅涨停门",
    "B02": "仅情绪门",
    "B03": "关闭双门",
    "A": "缩量贴 MA7",
    "C": "弱上穿",
    "AB": "缩量或突破",
    "BC": "突破或弱上穿",
    "ABC": "三类形态并集",
    "high": "前高突破",
    "second": "仅二次入场",
    "B11": "突破或二次入场",
    "B12": "MA7 回踩",
    "B13": "分位涨幅",
    "B14": "多概念扩散",
    "support": "MA28 支撑",
    "pullback": "突破后确认",
    "frontier": "旧前沿七维门槛",
}


def buys():
    return np.asarray(
        [
            (pool, gate, rank, -100, 100, gap, 0, *design.STOCK0)
            for pool, gate, rank, gap in product(
                design.POOLS, design.GATES, range(4), design.GAP
            )
        ],
        float,
    )


def terms():
    """保留覆盖形态的原始参数，第一档为对照，同分按此顺序。"""
    for key in ("B", "B01", "B02", "B03"):
        yield dict(form=key)
    for key in ("A", "AB", "ABC"):
        for band, vol in product((3.0, 2.0, 4.0), (0.8, 0.7, 0.9)):
            yield dict(form=key, band=band, shrink=vol)
    for key in ("C", "BC"):
        for pct, top, vol, weak in product(PCTS, TOPS, VOLS, (1.0, 0.9, 1.1)):
            yield dict(form=key, pct=pct, top=top, vol=vol, weak=weak)
    for days, pct, top, vol in product((20, 60), PCTS, TOPS, VOLS):
        yield dict(form="high", days=days, pct=pct, top=top, vol=vol)
    for key in ("second", "B11"):
        for days, pct, vol, touch in product((10, 5, 15), PCTS, VOLS, (1.0, 0.5, 2.0)):
            yield dict(form=key, days=days, pct=pct, vol=vol, touch=touch)
    for days, first, pct, vol, touch, breakage in product(
        (10, 5, 15), (2, 1, 3), PCTS, VOLS, (1.0, 0.5, 2.0), (0.0, 1.0, 2.0)
    ):
        yield dict(
            form="B12",
            days=days,
            first=first,
            pct=pct,
            vol=vol,
            touch=touch,
            breakage=breakage,
        )
    for quantile, top, vol in product(universe.QUANTILES, TOPS, VOLS):
        yield dict(form="B13", quantile=quantile, top=top, vol=vol)
    for minimum in (2, 1, 3, 4):
        yield dict(form="B14", minimum=minimum)
    for band in (3.0, 1.0, 2.0, 4.0, 5.0):
        yield dict(form="support", band=band)
    for days, band in product((3, 1, 5, 10), (2.0, 1.0, 3.0)):
        yield dict(form="pullback", days=days, band=band)
    for pct, vol, tail, amount, limit, strength, score in product(*FRONTIER):
        yield dict(
            form="frontier",
            pct=pct,
            vol=vol,
            top=10.5,
            tail=tail,
            amount=amount,
            limit=limit,
            strength=strength,
            score=score,
        )


def gt(a, b):
    return (a > b) & ~np.isclose(a, b, rtol=1e-12, atol=0.0)


class Forms:
    def __init__(self, x):
        self.x = x
        d = x.df
        for k in [
            "px",
            "lo",
            "ma7",
            "ma28",
            "high20",
            "high60",
            "amt_now",
            "amt_avg",
            "pct",
            "score",
            "count",
            "amount",
            "strength",
            "rising",
        ]:
            setattr(self, k, d[k].to_numpy())
        self.cross = d["cross"].to_numpy().astype(bool)
        self.tail = d["tail"].fillna(-np.inf).to_numpy()
        # admit 原属突破策略，前置了正涨幅要求。A、C 等形态可为阴线，只保留附加门本身。
        flags = x.flags[:, 0]
        extra = x.buy_args[4][0]
        for k in design.GATES:
            if (self.pct <= 0).any():
                neg = self.pct <= 0
                t, j = x.signals[neg].T
                extra[k, neg] = [
                    events.admit(k, 0.01, flag, risk, 0.0)
                    for flag, risk in zip(flags[neg], x.a.distress[t, j], strict=True)
                ]
        require(
            np.array_equal(extra[4], (flags & policy.WEAK) == 0) and extra[0].all(),
            "附加买点仍有涨幅门",
        )
        self.base = (self.amount >= 1.0) & (self.tail <= 0.75)
        self.double = (self.score >= 40) & (self.count >= 50)
        self.b = (
            self.cross
            & (self.pct > 5.5)
            & (self.pct <= 9.5)
            & (self.amt_now > 1.1 * self.amt_avg)
        )
        require(
            np.array_equal(
                self.b, d.setup.to_numpy() & (self.pct > 5.5) & (self.pct <= 9.5)
            ),
            "B 形态与线上不符",
        )
        self.backward()

    def backward(self):
        # (前 15 日到前 1 日) 均在同一信号截面上构造，从未读取下一交易日。
        p = self.x.a.p
        t, j = self.x.signals.T
        tp = t[:, None] - np.arange(1, 16)
        jp = j[:, None]
        require((tp >= 20).all(), "形态预热不足")
        prev = p.adj[tp, jp]
        prior = p.adj[tp - 1, jp]
        moving = pd.DataFrame(p.adj).rolling(7).mean().shift(1).to_numpy()
        m = moving[tp, jp]
        cross = gt(prev, m) & ~gt(prior, moving[tp - 1, jp])
        high = pd.DataFrame(p.adj).rolling(20).max().shift(1).to_numpy()[tp, jp]
        self.breakout = np.where(cross, p.pct[tp, jp], -np.inf)
        # 用 b+1 至 i-1 的最低相对价，排除突破当日与选股日。
        self.weakest = np.minimum.accumulate(
            np.column_stack([np.full(len(t), np.inf), prev[:, :-1] / m[:, :-1]]), axis=1
        )
        self.near = np.minimum.accumulate(
            np.where(gt(prev, high), np.abs(self.px[:, None] / prev - 1) * 100, np.inf),
            axis=1,
        )
        self.cached = {}

    def history(self, days, first, pct, breakage):
        key = (days, first, pct, breakage)
        if key not in self.cached:
            width = slice(first - 1, days)
            permitted = self.breakout[:, width] > pct
            if breakage is not None:
                permitted &= self.weakest[:, width] >= 1.0 - breakage / 100 - 1.0e-12
            self.cached[key] = permitted.any(axis=1)
        return self.cached[key]

    def mask(
        self,
        form,
        *,
        pct=5.5,
        top=9.5,
        vol=1.1,
        weak=1.0,
        tail=0.75,
        amount=1.0,
        limit=50,
        strength=-100,
        score=40,
        shrink=0.8,
        days=10,
        touch=1.0,
        first=1,
        breakage=None,
        band=3.0,
        quantile=95,
        minimum=2,
    ):
        if form == "B01":
            return self.b & self.base & (self.count >= 50)
        if form == "B02":
            return self.b & self.base & (self.score >= 40)
        if form == "B03":
            return self.b & self.base
        if form == "B13":
            pct = self.x.df["q" + str(quantile)].to_numpy()
        volume = self.amt_now > vol * self.amt_avg
        strong = (self.pct > pct) & (self.pct <= top) & volume
        b = self.cross & strong
        if form == "frontier":
            return (
                b
                & (self.tail <= tail)
                & (self.amount >= amount)
                & (self.score >= score)
                & (self.count >= limit)
                & (self.strength * 100 >= strength)
            )
        healthy = self.base & self.double
        if form in ("B", "B13"):
            return healthy & b
        if form == "B14":
            return healthy & b & (self.rising >= minimum)
        if form == "high":
            return (
                healthy
                & strong
                & gt(self.px, self.high20 if days == 20 else self.high60)
            )
        if form == "support":
            return (
                healthy
                & gt(self.ma7, self.ma28)
                & ((self.px / self.ma28 - 1) * 100 <= band)
            )
        if form == "pullback":
            return healthy & (self.near[:, days - 1] <= band)
        if form in ("B11", "B12", "second"):
            revisit = self.history(days, first, pct, breakage)
            back = (
                volume
                & gt(self.px, self.ma7)
                & (self.pct > 0)
                & (self.pct <= pct)
                & (self.lo <= self.ma7 * (1 + touch / 100))
                & revisit
            )
            return healthy & (back | b if form == "B11" else back)
        c = self.cross & ~b & (self.amt_now > weak * self.amt_avg)
        a = (
            ~gt(self.px, self.ma7)
            & gt(self.px, self.ma7 * (1 - band / 100))
            & (self.amt_now < shrink * self.amt_avg)
        )
        return (
            healthy & {"A": a, "C": c, "AB": a | b, "BC": b | c, "ABC": a | b | c}[form]
        )

    def args(self, keep):
        args = list(self.x.buy_args)
        args[2] = np.stack([order[keep[order]] for order in args[2]])
        args[10] = False
        return tuple(args)

    def adjusted(self, spec):
        result = copy(self.x)
        result.buy_args = self.args(self.mask(**spec))
        result.stock = False
        return result


def verify(forms):
    x = forms.adjusted(dict(form="B"))
    candidates = forms.mask(form="B") & x.buy_args[4][0, 4]
    d = x.df[candidates]
    expected = pd.read_csv(OUT / f"{x.mode}_candidates.csv", dtype={"day": str})
    require(
        set(zip(d.day, d.code, strict=True))
        == set(zip(expected.day, expected.code, strict=True)),
        "参考候选未对齐",
    )
    buy = np.asarray([12, 4, 0, -100, 100, 3, 0, *design.STOCK0], float)
    h, o = audit.trace(x, buy)
    old = pd.read_csv(OUT / f"{x.mode}_nav.csv", dtype={"day": str})
    require(
        h.day.equals(old.day) and np.allclose(h.nav, old.nav, atol=1e-10, rtol=0),
        "形态对照逐日不符",
    )
    old = pd.read_csv(OUT / f"{x.mode}_orders.csv", dtype={"signal": str})
    require(
        o.signal.equals(old.signal)
        and o.code.equals(old.code)
        and np.allclose(o.net, old.net, equal_nan=True),
        "形态对照逐笔不符",
    )
    print(
        x.mode,
        "original",
        len(d),
        len(o),
        int(o.net.notna().sum()),
        h.nav.iloc[-1],
        flush=True,
    )


def main():
    check()
    a = universe.assets()
    stats = []
    for mode in ("joint_fin", "online"):
        x = universe.tape(a, mode)
        forms = Forms(x)
        verify(forms)
        for i, spec in enumerate(terms()):
            keep = forms.mask(**spec)
            stats.append(
                dict(
                    mode=mode,
                    form_id=i,
                    **spec,
                    candidates=int(keep.sum()),
                    missing=int((keep & x.df["tail"].isna().to_numpy()).sum()),
                )
            )
        del x, forms
    df = pd.DataFrame(stats)
    csv("technical/signals.csv", df)
    print(
        df.groupby(["mode", "form"]).candidates.agg(["size", "min", "max"]).to_string(),
        flush=True,
    )


if __name__ == "__main__":
    main()
