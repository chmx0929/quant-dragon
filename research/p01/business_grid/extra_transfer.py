"""内置阈值、历史卖点及技术形态的同参数迁移。保留逐日重放、独立空仓起算与 L1 生效后的结果。"""

import argparse
from functools import partial
from unittest.mock import patch
import numpy as np
import pandas as pd

from . import (
    audit,
    design,
    events,
    halt,
    historical_exits as ex,
    historical_search as hist,
)
from . import (
    integrated,
    interior,
    kernel,
    replay,
    technical_forms as forms,
    technical_universe as universe,
)
from .attribution import CORE
from .settings import COST, OUT, TRAIN, SCREEN, check, require

ROOT = OUT / "extra_transfer"
INPUTS = {
    "historical": (ex.ROOT, hist.MODES, "winners"),
    "internal": (interior.ROOT, CORE, "winners"),
    "technical": (universe.DIR, ("joint_fin", "online"), "best"),
}


def duration(h, o):
    # 用信号日历的位置衡量实际股票风险敞口。未平仓只计至末日。
    pos = pd.Series(np.arange(len(h)), index=h.day)
    opened = o[o.entry.notna()]
    if not len(opened):
        return dict(hold_days=0, max_days=0, max_calendar=0)
    start = opened.entry.map(pos)
    finish = opened.exit.map(pos).fillna(len(h))
    span = finish - start
    require(span.min() > 0 and span.sum() == h.positions.sum(), "持仓交易日之和不一致")
    first = pd.to_datetime(opened.entry, format="%Y%m%d")
    last = pd.to_datetime(opened.exit.fillna(h.day.iloc[-1]), format="%Y%m%d")
    return dict(
        hold_days=float(span.mean()),
        max_days=int(span.max()),
        max_calendar=int((last - first).dt.days.max()),
    )


def limits(h, o):
    z = halt.stopped(h, o)
    i = z["flat_day"]
    nav = h.nav.copy()
    if i:
        at = h.day == i
        require(at.sum() == 1, "L1 清仓日缺失")
        nav.loc[h.day > i] = nav.loc[at].iloc[0]
    require(abs(z["limited_equity"] - nav.iloc[-1]) < 1.0e-9, "L1 期末不同")
    for key, day in [("limited_later", TRAIN), ("limited_2026", SCREEN)]:
        z[key] = nav.iloc[-1] / nav.loc[h.day <= day].iloc[-1] - 1
    return z


class Account:
    def __init__(self, key):
        self.key = key
        src, modes, filename = INPUTS[key]
        self.modes = modes
        self.winners = pd.read_csv(src / (filename + ".csv"))
        require(
            set(self.winners["mode"]) == set(modes)
            and not self.winners.duplicated(["mode", "choice"]).any(),
            "专项选择未到齐",
        )
        if key == "technical":
            self.b = forms.buys()
            self.s = np.asarray(list(design.sells()), np.int32)
            self.forms = list(forms.terms())
            self.a = universe.assets()
        else:
            self.b = pd.read_parquet(src / "buy.parquet").to_numpy()
            self.a = events.assets()
            events.with_book(self.a, "base")
            if key == "historical":
                self.s = pd.read_csv(src / "sell.csv")[list(ex.FIELDS)].to_numpy(
                    np.int32
                )
                self.stock = ex.stock(self.a)
                self.groups = [
                    ex.classification(*v) for v in ex.chart(self.a.p, self.a.df)
                ]
            else:
                self.s = interior.encoded(
                    pd.read_parquet(src / "sell.parquet").to_numpy()
                )

    def sampling(self, mode):
        self.target = mode
        if self.key == "technical":
            self.x = universe.tape(self.a, mode)
            self.fx = forms.Forms(self.x)
        else:
            self.x = events.tape(self.a, mode, stock=False)
            if self.key == "internal":
                self.parts = interior.masks(self.x)

    def replay(self, row, **options):
        f, i = divmod(int(row.buy_id), len(self.b))
        b = self.b[i]
        s = self.s[int(row.sell_id)]
        if self.key == "technical":
            require(f == row.form_id and i == row.entry_id, "技术形态编号失配")
            return audit.trace(self.fx.adjusted(self.forms[f]), b, s, **options)
        require(f == 0, "专项买点越界")
        with patch.object(audit, "trace", partial(audit.trace, **options)):
            if self.key == "internal":
                return interior.trace(self.x, b, s, self.parts)
            x, buy = interior.direct_args(self.x, b)
            return ex.trace(
                x, buy, s, self.stock, self.groups[int(self.target != "online")]
            )

    def evaluate(self, row, path):
        h, o = self.replay(row)
        z = audit.summary(h, o)
        seg = audit.slices(h, o)
        out = dict(
            source=row.mode,
            target=self.target,
            choice=row.choice,
            buy_id=row.buy_id,
            sell_id=row.sell_id,
            **z,
            **duration(h, o),
            **limits(h, o),
        )
        for tag in ("train", "later", "2025", "2026"):
            for field in ("equity", "dd", "n", "win"):
                out[tag + "_" + field] = seg.at[tag, field]
        out["cost_plus_30bp"] = self.replay(row, cost=COST + 0.003)[0].nav.iloc[-1] - 1
        for label, day in [("later", TRAIN), ("2026", SCREEN)]:
            start = self.a.p.pos[h.loc[h.day > day, "day"].iloc[0]]
            hh, oo = self.replay(row, start=start)
            stats = audit.summary(hh, oo)
            out["restart_" + label] = stats["equity"] - 1
            out["restart_dd_" + label] = stats["dd"]
            out["restart_n_" + label] = stats["n"]
        if self.target == row.mode:
            audit.verify_summary([getattr(row, k) for k in kernel.FIELDS], h, o)
            z = integrated.annotate(self.x, o) if self.target == integrated.MODE else o
            folder = path / self.target / row.choice
            replay.persist(folder, "orders", z)
            replay.persist(folder, "nav", h)
            replay.persist(folder, "slices", seg.reset_index())
        return out


def run(key):
    path = ROOT / key
    account = Account(key)
    rows = []
    for target in account.modes:
        account.sampling(target)
        for row in account.winners.itertuples():
            rows.append(account.evaluate(row, path))
        print(key, target, len(rows), flush=True)
    data = pd.DataFrame(rows)
    own = data[data.source == data.target].copy()
    require(len(data) == len(own) * len(account.modes), "迁移口径缺失")
    replay.persist(path, "transfer", data)
    replay.persist(path, "own", own)
    own = own[own.choice.isin(("train", "balanced", "full"))]
    print(
        own[
            [
                "source",
                "choice",
                "n",
                "equity",
                "dd",
                "stop_day",
                "limited_equity",
                "limited_later",
                "limited_2026",
            ]
        ]
        .round(4)
        .to_string(index=False),
        flush=True,
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("key", choices=tuple(INPUTS))
    args = parser.parse_args()
    check()
    run(args.key)


if __name__ == "__main__":
    main()
