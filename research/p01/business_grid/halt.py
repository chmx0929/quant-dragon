"""对连续回测叠加线上 L1 门。按历史最大回撤触发，当时在途持仓继续按原规则减至空仓。"""

import numpy as np
import pandas as pd

from config import v7
from engine.v7_kill_switch import _max_drawdown
from . import audit, events, fin_universe, inside, peers, relevance
from .settings import check, csv, require

ACTIVE = (
    "online",
    *(k for k in fin_universe.MODES if k != "joint_fin_seen"),
    *(k for k in relevance.VARIANTS if k not in ("joint_visible", "joint_cap")),
    *inside.PARENTS,
)


def stopped(h, o):
    """仅在空仓才能发新单的新开规则下，第一次触发到下次空仓之间的持仓路径相同。"""
    require(
        v7.KILL_SWITCH_ENABLED and v7.KILL_L1_DD == 40.0 and v7.KILL_L0_DD == 30.0,
        "风控配置变化",
    )
    nav = h.nav.to_numpy()
    draw = (1 - nav / np.maximum.accumulate(np.r_[1.0, nav])[1:]) * 100
    require(abs(draw.max() - _max_drawdown([1.0, *nav])) < 1e-9, "账户风控回撤不符")
    stop = np.flatnonzero(draw >= v7.KILL_L1_DD)
    warn = np.flatnonzero(draw >= v7.KILL_L0_DD)
    at = stop[0] if len(stop) else len(nav)
    flat = np.flatnonzero(h.positions.to_numpy()[at:] == 0)
    settled = at + flat[0] if len(flat) else len(nav) - 1
    first = h.day.iloc[at] if len(stop) else ""
    old = o[o.signal < first] if first else o
    view = h.iloc[: settled + 1]
    z = audit.summary(view, old)
    if first:
        require(
            z["n"] == view.sells.sum()
            and (h.buys.iloc[at + 1 : settled + 1] == 0).all(),
            "停机后新增",
        )
        if not h.positions.iloc[settled]:
            require(
                abs(z["equity"] - np.prod(1.0 + old.net.dropna())) < 1e-8,
                "停机账本不平",
            )
    return dict(
        warning=h.day.iloc[warn[0]] if len(warn) else "",
        stop_day=first,
        flat_day=h.day.iloc[settled] if len(flat) else "",
        limited_equity=z["equity"],
        limited_dd=z["dd"],
        limited_n=z["n"],
        limited_win=z["win"],
        blocked=len(o) - len(old),
    )


def main():
    check()
    a = events.assets()
    rows = []
    for book in peers.BOOKS:
        events.with_book(a, book)
        for mode in ACTIVE:
            x = inside.tape(a, mode, stock=False)
            h, o = audit.trace(x)
            first = audit.summary(h, o)
            result = stopped(h, o)
            rows.append(dict(book=book, mode=mode, **first, **result))
        print(book, len(rows), flush=True)
    frame = pd.DataFrame(rows)
    csv("stop_fixed.csv", frame)
    print(
        frame[(frame.book == "base") & (frame.stop_day != "")][
            ["mode", "stop_day", "flat_day", "equity", "limited_equity", "limited_n"]
        ]
        .round(4)
        .to_string(index=False),
        flush=True,
    )


if __name__ == "__main__":
    main()
