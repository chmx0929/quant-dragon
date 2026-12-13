"""跨账户统一的盯市、分段和年度统计。单位除日期与净值外均为百分数。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from .common import COST, END, SHORT, START, TRAIN

SLICES = {
    "full": (START, END),
    "early": (START, TRAIN),
    "late": ("20250101", END),
    "since24": ("20240101", END),
    "recent47": (SHORT, END),
    **{str(y): (f"{y}0101", min(f"{y}1231", END)) for y in range(2022, 2027)},
}


@dataclass
class Result:
    nav: pd.DataFrame
    orders: pd.DataFrame

    def save(self, folder):
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        self.nav.to_csv(folder / "nav.csv", index=False, encoding="utf-8-sig")
        self.orders.to_csv(folder / "orders.csv", index=False, encoding="utf-8-sig")

    @classmethod
    def load(cls, folder):
        opts = dict(
            dtype={
                k: str
                for k in [
                    "day",
                    "signal",
                    "entry",
                    "exit_signal",
                    "exit",
                    "confirmed",
                    "group",
                    "code",
                ]
            }
        )
        return cls(
            pd.read_csv(Path(folder) / "nav.csv", **opts),
            pd.read_csv(Path(folder) / "orders.csv", **opts).fillna(
                {"exit": "", "entry": "", "exit_signal": ""}
            ),
        )

    def metrics(self, case, start=None, end=None, cost=COST):
        dst = self.nav
        day = dst.day.to_numpy(str)
        left = int(np.searchsorted(day, start)) if start else 0
        right = int(np.searchsorted(day, end, side="right")) if end else len(day)
        if not (0 <= left < right <= len(day)):
            raise ValueError("不在净值区间")
        scale = dst.nav.iat[left - 1] if left else 1.0
        obs = dst.iloc[left:right]
        v = np.r_[1.0, obs.nav.to_numpy() / scale]
        rr = v[1:] / v[:-1] - 1
        dd = 1 - v / np.maximum.accumulate(v)
        ib = int(np.argmax(dd))
        ia = int(np.argmax(v[: ib + 1]))
        duration = (pd.Timestamp(obs.day.iat[-1]) - pd.Timestamp(obs.day.iat[0])).days
        tx = self.orders
        tx = tx[(tx.entry != "") & (tx.entry <= day[right - 1])]
        sold = tx[
            (tx.exit >= day[left]) & (tx.exit <= day[right - 1]) & (tx.exit != "")
        ]
        entered = tx[tx.entry >= day[left]]
        closed = sold.net.to_numpy(float)
        positive = closed > 1e-10
        n = len(closed)
        # 净值增长从上一交易日收盘算，已结胜率按离场日归属。跨年旧仓不可重置成本。
        return dict(
            case=case,
            start=obs.day.iat[0],
            end=obs.day.iat[-1],
            sessions=right - left,
            cost=100 * cost,
            total=100 * (v[-1] - 1),
            cagr=100 * (v[-1] ** (365.2425 / max(duration, 1)) - 1)
            if duration >= 180
            else None,
            dd=100 * dd[ib],
            peak=day[left + ia - 1] if left + ia > 0 else "initial",
            trough=day[left + ib - 1] if ib else "initial",
            closed=n,
            wins=int(positive.sum()),
            win=100 * positive.mean() if n else None,
            mean=100 * closed.mean() if n else None,
            median=100 * np.median(closed) if n else None,
            entry_days=entered.entry.nunique(),
            open_end=int(obs.positions.iat[-1]),
            exposure=100 * np.mean(1 - obs.cash / obs.nav),
            worst_day=100 * rr.min(),
            best_day=100 * rr.max(),
            ex_best=100 * (v[-1] / max(1, 1 + rr.max()) - 1),
            ex_best5=100 * (v[-1] / np.prod(1 + np.maximum(np.sort(rr)[-5:], 0)) - 1),
            missed=int(obs.missed.sum()),
            delayed=int(obs.delayed.sum()),
            hold=sold.hold.mean() if n else None,
            gain_loss=-closed[positive].mean() / closed[closed < 0].mean()
            if positive.any() and (closed < 0).any()
            else None,
            daily_sharpe=np.sqrt(242) * rr.mean() / rr.std(ddof=1)
            if len(rr) > 1 and rr.std(ddof=1) > 0
            else None,
        )

    def sliced(self, case, cost=COST):
        return [
            dict(slice=k, **self.metrics(case, a, b, cost))
            for k, (a, b) in SLICES.items()
        ]


def evidence(p, index, code_col):
    return dict(
        day=str(p.days[index]),
        code=str(p.codes[code_col]),
        open=float(p.open[index, code_col]),
        pre_close=float(p.pre_close[index, code_col]),
        factor=float(p.factor[index, code_col]),
    )


def benchmark(p, left, right):
    nav = p.market[left:right] / p.market[left]
    curve = np.r_[1, nav]
    return dict(
        total=float(100 * (curve[-1] - 1)),
        dd=float(100 * np.max(1 - curve / np.maximum.accumulate(curve))),
    )
