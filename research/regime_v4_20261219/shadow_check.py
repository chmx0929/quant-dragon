"""纸面函数逐日与两种预算、两种分支核对。只读验证面板。"""

from __future__ import annotations
from online.a21337.portfolio import limit_price
from .engine import NORMAL, LOW, CAP, SID
from .nested import fixed
from .revisit import full_book
from .shadow import regime, decision, bid_fen
from .validation import persist


def boundaries(days):
    selected = days[:61]
    rows = [(d, 20, 12) for d in selected]
    t = selected[-1]
    full = regime(t, selected, rows)
    assert full.high and not full.cooling
    assert decision(full, 2903, 2500) == (-50, 1250)
    assert decision(full, 1277, 5000, use_height=False) == (0, 5000)
    rows[-1] = (t, 0, 0)
    equal = regime(t, selected, rows)
    assert not equal.cooling and not equal.high
    rows[-2] = (selected[-2], 19, 12)
    assert regime(t, selected, rows).cooling
    assert [bid_fen(1000, 900, 1100, c) for c in (0, -50, -100)] == [999, 994, 989]
    assert bid_fen(1000, 995, 1100, -100) is None
    for bad in (
        rows[:-1],
        rows[1:] + [rows[-1]],
        rows[:-1] + [(t, 0, 3)],
        rows[:-1] + [(t + 1, 1, 2)],
        rows[:-1] + [(t, -1, 1)],
    ):
        try:
            regime(t, selected, bad)
        except ValueError:
            continue
        raise AssertionError("误接受不完整输入")


def verify(early):
    b = full_book(early)
    x = b.x
    dates = x.days.tolist()
    boundaries(dates)
    counts = b.m["count"].astype(int).tolist()
    heights = b.m.board.astype(int).tolist()
    assert (b.m["count"] == counts).all() and (b.m.board == heights).all()
    limits = list(zip(dates, counts, heights, strict=True))
    plans = {k: b.plan(fixed()[k]) for k in ("L50", "L50H")}
    checks = quotes = 0
    for t in range(60, len(dates)):
        state = regime(dates[t], dates[t - 60 : t + 1], limits[t - 60 : t + 1])
        for key, p in plans.items():
            current = p[t]
            branch = 2903 if b.bull[t] else 1277
            for column, prior in ((NORMAL, 5000), (LOW, 2500)):
                cap, portion = decision(state, branch, prior, use_height=key == "L50H")
                assert cap == current[CAP] and portion == round(current[column] * 10000)
                checks += 1
            if current[SID] and t + 1 < len(dates):
                src, j = x.bars.index[abs(int(current[SID]))]
                assert x.bars.sessions[src + 1] == x.days[t + 1]
                q = x.bars.values[src + 1, j]
                if q[9]:
                    r, a, h = map(int, q[[0, 6, 5]])
                    assert bid_fen(r, a, h, cap) == limit_price(r, a, h, cap)
                    quotes += 1
    return dict(
        early=early,
        start=dates[60],
        end=dates[-1],
        sessions=len(dates) - 60,
        budget_cap=checks,
        prices=quotes,
        mismatch=0,
    )


if __name__ == "__main__":
    print(persist("shadow_check", [verify(False), verify(True)]))
