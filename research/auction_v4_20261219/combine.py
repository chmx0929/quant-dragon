"""前一轮事前降温限价与单笔卖单及仓位的交叉核对。全是研究对照。"""

from __future__ import annotations

from copy import copy
from itertools import product
import numpy as np
import pandas as pd

from .config import STARTS, HERE, DIRECT, filehash, table
from .guarded import History, BASE
from .single import checked, strategies, R25
from .exposure import stats
from .balance import MAIN, weighted
from .challenge import canonical
from .risk import diagnostics, equalize
from .resilience import compare, quick, windows, faults, penetrated
from .evaluate import intervals
from .study import cooling
from .reoffer import policy


PIN = "8338455e3c0f6b7d6c14fda5392ade254ad0e8489045bb2687a63f9531652011"
OLDER = HERE.parent / "regime_v4_20261219" / "results"
BASIC = ("v4", "R25", "D20half", "hybrid")
SELECT = ("L50", "L50_R25", "L50_D20half", "L50_hybrid", "L50_reserve", "L50_fresh")
EXTRA = (
    "L50H",
    "L50X",
    "L50H_hybrid",
    "L50X_hybrid",
    "olderH",
    "olderX",
    "olderH_hybrid",
    "olderX_hybrid",
)
ESTIMATES = (
    "matched",
    "open",
    "direct",
    "miss",
    "tick",
    "late",
    "adverse",
    "minute",
    "repair",
)


def discounted(a, flag, n=50):
    b = copy(a)
    b.p = a.p.copy()
    b.p[flag, 1] -= n
    return b


def heat_flags(a, level=95):
    # 旧 L50 对压力窗自 2011 年第一天才积累降温和高板指标。
    # 其他时钟（个股的过去行情和本轮 R25 等）继续沿用独立实验各自的定义。
    start = int(a.days.searchsorted(20110101))
    count = a.x.frame["count"].iloc[start:]
    board = a.x.frame.board.iloc[start:]
    cool = np.r_[np.zeros(start, bool), cooling(count, 20, 60, level)]
    high = np.r_[np.zeros(start, bool), board.rolling(5).sum().ge(60).to_numpy()]
    return cool, high


def designs(a, s):
    known = strategies(a, s)
    out = {}

    def save(label, b, tag, w=None):
        _, rule, k = known[tag]
        if w is not None:
            k = k * w
        assert k.max() <= 1.25
        out[label] = (b, (weighted(b, k), rule, k))

    for name in BASIC:
        save(name, a, name)
    cold, hot = heat_flags(a)
    first = discounted(a, cold)
    if s == 20110101:
        save("warm2010", discounted(a, a.cool), "v4")
        save("warm2010_hybrid", discounted(a, a.cool), "hybrid")
    for label in SELECT:
        save(label, first, "v4" if label == "L50" else label.split("_", 1)[1])
    boards = {"L50": hot}
    if s >= MAIN:
        old = pd.read_csv(OLDER / "daily_limits.csv").set_index("day").reindex(a.days)
        med = old.older_top.rolling(5).sum()
        selected = a.days >= s
        assert med[selected].notna().all()
        np.testing.assert_array_equal(
            old.board.to_numpy()[selected], a.x.frame.board.to_numpy()[selected]
        )
        boards["older"] = med.ge(60).to_numpy()
    for key, high in boards.items():
        skipped = copy(first)
        skipped.p = first.p.copy()
        skipped.p[high, 0] = 0
        for tag in ("v4", "hybrid"):
            suffix = "" if tag == "v4" else "_hybrid"
            save(key + "H" + suffix, first, tag, np.where(high, 0.5, 1.0))
            save(key + "X" + suffix, skipped, tag)
    return out


def crosscheck(summary):
    reference = pd.read_csv(OLDER / "actions.csv")
    baseline = table("single")
    for row in summary.itertuples():
        if row.mode in ("matched", "direct") and row.tag in (
            "v4",
            "L50",
            "L50H",
            "L50X",
        ):
            alt = "matched" if row.mode == "matched" else "direct_only"
            code = "V4" if row.tag == "v4" else row.tag
            q = reference[
                (reference.origin == row.start)
                & (reference.code == code)
                & reference["mode"].eq(alt)
            ].iloc[0]
        elif row.tag in BASIC:
            q = baseline[
                (baseline.start == row.start)
                & (baseline.tag == row.tag)
                & baseline["mode"].eq(row.mode)
            ].iloc[0]
        else:
            continue
        np.testing.assert_allclose(
            [row.n, row.w, row.gain, row.dd],
            [q.n, q.w, q.gain, q.dd],
            rtol=1e-9,
            atol=1e-10,
        )


def vicinity(a, s, bundle):
    w = bundle["hybrid"][1][2]
    rows = []
    for mode in ("matched", "open", "direct", "miss"):
        v = quick(a.run(s, BASE, mode))
        h = quick(bundle["hybrid"][1][0].run(s, R25, mode))
        for level, bp, prem in product(
            (90, 95, 100), (40, 45, 50, 55, 60), (15, 25, 35)
        ):
            b = weighted(discounted(a, heat_flags(a, level)[0], bp), w)
            out = quick(b.run(s, policy(prem, 2), mode))
            rows.append(
                dict(
                    start=s,
                    mode=mode,
                    ratio=level,
                    discount=bp,
                    ask=prem,
                    vs_hybrid=(out["gain"] + 1) / (h["gain"] + 1) - 1,
                    **compare(v, out),
                )
            )
    return rows


def delay(a, s, variant):
    b, r, _ = variant
    f = b.frame(s, r)
    ref = quick(a.run(s, BASE))
    z = np.zeros((len(a.days), 3))
    rows = []
    for day, row in f[(f.active > 0) & (f.sold > 0) & (f.late < 2)].iterrows():
        i = a.days.searchsorted(day)
        z[i, 2] = 2
        out = quick(b.run(s, r, shock=z))
        z[i, 2] = 0
        rows.append(
            dict(
                start=s,
                day=day,
                code=a.x.stocks[abs(int(row.sid))],
                **compare(ref, out),
            )
        )
    return rows


def evaluate():
    assert __debug__ and filehash(HERE / "COMBINE_PLAN.md") == PIN
    rows, annual, deals, paired, risks, around, misses, depth, months, errors = (
        [] for _ in range(10)
    )
    for early in (False, True):
        a = History(early)
        for s in STARTS[-1:] if early else STARTS[:-1]:
            designs_ = designs(a, s)
            variants = {k: v[1] for k, v in designs_.items() if k in SELECT[:-1]}
            if s in (20170101, 20110101):
                months += windows(a, variants, early)
            around += vicinity(a, s, designs_)
            misses += faults(a, variants, s)[0]
            errors += delay(a, s, variants["L50_hybrid"])
            if s in (MAIN, DIRECT):
                depth += penetrated(a, variants, s)
            for mode in ESTIMATES:
                active = {}
                for tag, (initial, triple) in designs_.items():
                    b, r, w = triple
                    audit = mode == "matched" and s in (MAIN, DIRECT)
                    v, t, extra = checked(initial, s, triple, mode, audit)
                    active[tag] = v
                    rec = dict(start=s, mode=mode, tag=tag)
                    rows.append(dict(**rec, **stats(v), **extra))
                    if mode == "matched" and s in (MAIN, DIRECT, 20110101):
                        annual += [dict(**rec, **row) for row in intervals(v)]
                        if s in (MAIN, DIRECT) and tag in (*BASIC, *SELECT):
                            deals += [dict(**rec, **q) for q in t]
                    if mode in ("matched", "open", "direct") and tag in SELECT:
                        for ref in ("v4", "hybrid"):
                            target = diagnostics(active[ref])
                            for criterion in ("mean", "vol"):
                                equal = equalize(
                                    initial, v, w, r, s, mode, target, criterion
                                )
                                if equal is not None:
                                    risks.append(
                                        dict(
                                            **rec,
                                            base=ref,
                                            metric=criterion,
                                            relative=(equal["gain"] + 1)
                                            / (1 + target["gain"])
                                            - 1,
                                            **equal,
                                        )
                                    )
                if mode == "matched" and s in (MAIN, DIRECT):
                    joined = pd.concat(
                        {
                            k: v[
                                [
                                    "order",
                                    "bought",
                                    "sold",
                                    "win",
                                    "fraction",
                                    "nav",
                                    "bid1",
                                    "px1",
                                    "ask",
                                    "sold_fen",
                                ]
                            ]
                            for k, v in active.items()
                            if k in ("v4", "hybrid", "L50_hybrid")
                        },
                        axis=1,
                    )
                    joined.columns = ["_".join(k) for k in joined.columns]
                    joined.insert(0, "start", s)
                    paired.append(joined.reset_index())
    summary = pd.DataFrame(rows)
    crosscheck(summary)
    return dict(
        summary=summary,
        annual=pd.DataFrame(annual),
        trades=pd.DataFrame(deals),
        daily=pd.concat(paired, ignore_index=True),
        risks=pd.DataFrame(risks),
        near=pd.DataFrame(around),
        common=pd.DataFrame(misses),
        depth=pd.DataFrame(depth),
        windows=pd.DataFrame(months),
        delays=pd.DataFrame(errors),
    )


def verify():
    for name, data in evaluate().items():
        target = HERE / "combined" / (name + ".csv")
        if canonical(data) != target.read_text(encoding="utf8"):
            raise ValueError(f"交叉试验 {name} 不一致")
        print(name, len(data), "复算一致", flush=True)


if __name__ == "__main__":
    verify()
