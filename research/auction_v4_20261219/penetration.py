"""对开盘不能确定成交的限价单，测试更严格的穿价幅度、持续时间和单日遗漏。"""

import numpy as np
from .guarded import History, BASE, RULE, TESTS
from .config import STARTS, write
from .stability import pair
from .verify import minute_book


def iter_fills(a, d, rec):
    t = int(a.days.searchsorted(d))
    sid = abs(int(rec.sid))
    code = a.x.stocks[sid]
    loc, j = a.x.bars.index[sid]
    assert a.days[t] == a.x.bars.sessions[t] and loc == rec.src
    q = a.x.bars.values[t, j]
    raw = minute_book().get(f"{code}_{d}")
    for slot, lmt, px in (
        (0, rec.bid1, rec.px1),
        (1, rec.bid2, rec.px2),
        (2, rec.ask, rec.sold_fen),
    ):
        if not px:
            continue
        buy = slot < 2
        opening = bool(q[12]) and (q[1] < lmt if buy else q[1] > lmt)
        delta = (lmt - q[3]) if buy else (q[2] - lmt)
        assert delta > 0
        count, first, last = -1, 0, 0
        if raw is not None:
            hits = raw[raw[:, 3] < lmt if buy else raw[:, 2] > lmt, 0]
            assert len(hits)
            count = len(hits)
            first, last = int(hits[0]), int(hits[-1])
        yield (
            dict(
                day=d,
                signal=int(a.days[loc]),
                code=code,
                slot=slot,
                limit=lmt,
                price=px,
                reference=q[0],
                opening=opening,
                matched=bool(q[12]),
                extra=delta,
                bars=count,
                first=first,
                last=last,
                raised=bool(slot == 2 and lmt > q[6]),
            )
        )


def stricter(a, s, r, kind, level, only=0):
    """前向确定每个新增失败。每次变更后重算新持仓，不沿用原路径以后尚未发生的失败。"""
    shocks = np.zeros((len(a.days), 3))
    last = 0
    faults = []
    while True:
        f = a.frame(s, r, shock=shocks)
        changed = False
        for d, v in f.loc[
            (f.index > last) & ((f.bought > 0) | (f.sold > 0))
        ].iterrows():
            for item in iter_fills(a, d, v):
                if item["opening"]:
                    continue
                slot = item["slot"]
                if only == 1 and slot != 1 or only == 2 and not item["raised"]:
                    continue
                if kind == "fen":
                    missed = item["extra"] <= level
                elif kind == "bp":
                    missed = 10000 * item["extra"] <= level * item["reference"]
                elif kind == "bars":
                    missed = 0 <= item["bars"] < level
                elif kind == "missing":
                    missed = item["bars"] < 0
                else:
                    raise ValueError(kind)
                if missed:
                    t = a.days.searchsorted(d)
                    assert not shocks[t, slot]
                    shocks[t, slot] = 1.0
                    faults.append(item)
                    changed = True
                    last = d
                    break
            if changed:
                break
        if not changed:
            return f, faults


def run():
    scans, prices, disturb = [], [], []
    for early in (False, True):
        a = History(early)
        for s in STARTS[-1:] if early else STARTS[:-1]:
            for tag, rule in (("v4", BASE), ("mature", RULE)):
                if s in (20200101, 20250116):
                    f = a.frame(s, rule)
                    for day, v in f.loc[(f.bought > 0) | (f.sold > 0)].iterrows():
                        prices.extend(
                            dict(start=s, tag=tag, **r) for r in iter_fills(a, day, v)
                        )
            tests = {
                "fen": (1, 2, 3, 4, 5),
                "bp": (5, 10, 20, 30, 50),
                "bars": (2, 3, 5, 10),
                "missing": (1,),
            }
            for kind, levels in tests.items():
                if s < 20200101 and kind in ("bars", "missing"):
                    continue
                for level in levels:
                    orig, e = stricter(a, s, BASE, kind, level)
                    for name, rule, only in (
                        ("mature", RULE, 0),
                        ("all_bid", TESTS["all_bid"], 0),
                        ("only_alt", RULE, 1),
                        ("only_new_exit", RULE, 2),
                    ):
                        f, items = stricter(a, s, rule, kind, level, only)
                        x = orig if only == 0 else a.frame(s, BASE)
                        scans.append(
                            dict(
                                start=s,
                                tag=name,
                                kind=kind,
                                level=level,
                                v4fail=len(e) if only == 0 else 0,
                                fail=len(items),
                                **pair(x, f),
                            )
                        )
                        if (
                            name == "mature"
                            and s in (20200101, 20250116)
                            and kind != "missing"
                        ):
                            disturb.extend(
                                dict(start=s, kind=kind, level=level, **r)
                                for r in items
                            )
    write("path_crossings", prices)
    write("path_faults", disturb)
    d = write("depth", scans)
    sub = d[(d.tag == "mature") & d.start.isin((20200101, 20240101, 20250116))]
    print(
        sub.pivot(index=["kind", "level"], columns="start", values="relative").round(5)
    )


if __name__ == "__main__":
    run()
