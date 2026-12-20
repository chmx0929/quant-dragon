"""主表完成后的指标剥离。操作前先冻结风险动作，用同一组历史机会重放每一个市场门。"""

from __future__ import annotations
from itertools import product, permutations
from hashlib import sha256
from pathlib import Path
import numpy as np
import pandas as pd
from research.board_v4_20261220.accounts import brief, daily
from research.auction_v4_20261219.single import R25
from research.regime_v4_20261219 import panel
from .signals import Universe, G, MAIN, R, S, mood
from .grid import Scan
from .robust import CUTOFFS, WINDOWS, REFERENCE
from .market import CORE, flow, events
from .focus import candidate

PIN = "9084aaebadb5a1cbd2ac96784afeaa0fda78e5fcffb797be7fd514ecc3b0cf15"
PERIODS = ((20170101, MAIN), (MAIN, G), (MAIN, 0), (G, 0), (R, 0))
MODES = ("matched", "direct")
ALL = 31
EPS = 1e-10


def masks(u, w=20, h=240, c=80):
    z = u.tape.state(w, h)
    risk = z + 1e-12 >= c / 100
    low = risk[:, 1]
    promo = risk[:, 3]
    loss = risk[:, 4]
    return {
        "C": np.zeros(len(z), bool),
        "D": np.isfinite(z).all(axis=1) & promo & (low | loss),
        "D2": promo & low,
        "promotion": promo,
        "premium": low,
        "damage": loss,
        "double_loss": promo & loss,
    }


def lagged(x, n):
    if not n:
        return x
    return np.r_[np.zeros(n, bool), x[:-n]]


def gate(u, subset, lag=0):
    keys = [k for j, k in enumerate(CORE) if subset & (1 << j)]
    level = (
        1 - u.tape.state(3, 120, keys).mean(axis=1)
        if keys
        else np.full(len(u.days), np.nan)
    )
    if lag:
        level = np.r_[np.full(lag, np.nan), level[:-lag]]
    score = mood(u.m, level)
    active = (score >= 70) & (u.m["count"].to_numpy() >= 80)
    u.prepare("subset", active)
    if not lag and subset in (0, ALL):
        original = "strength" if subset else "omit"
        np.testing.assert_array_equal(score, u.ratings[original])
        np.testing.assert_array_equal(u.books["subset"].p, u.books[original].p)
    return "+".join(keys) or "omit"


def marginal(u):
    bits = masks(u)
    stored = []
    scores = []
    cases = []
    for code in range(32):
        key = gate(u, code)
        for rule in ("C", "D", "D2"):
            item = u.make("subset", keep=50, custom=bits[rule])
            if code == ALL and rule != "D2":
                np.testing.assert_array_equal(item[1][0].p, candidate(u, rule)[1][0].p)
            for (s, e), mode in product(PERIODS, MODES):
                stored.append(
                    dict(
                        start=s,
                        stop=e,
                        mode=mode,
                        rule=rule,
                        subset=code,
                        names=key,
                        **brief(item, s, mode, e or None),
                    )
                )
    df = pd.DataFrame(stored)
    order = list(permutations(range(5)))
    for (s, e, mode, rule), f in df.groupby(
        ["start", "stop", "mode", "rule"], sort=False
    ):
        z = f.set_index("subset").sort_index()
        assert len(z) == 32
        values = z[["gain", "dd", "win"]].to_numpy(float)
        values[:, 0] = np.log1p(values[:, 0])
        contributions = np.zeros((5, 3))
        for arrangement in order:
            current = 0
            for j in arrangement:
                next_code = current | (1 << j)
                contributions[j] += values[next_code] - values[current]
                current = next_code
        contributions /= len(order)
        np.testing.assert_allclose(
            contributions.sum(axis=0), values[-1] - values[0], rtol=0, atol=1e-12
        )
        for j, key in enumerate(CORE):
            base = np.array([x for x in range(32) if not x & (1 << j)])
            shift = values[base | (1 << j)] - values[base]
            meta = dict(start=s, stop=e, mode=mode, rule=rule, component=key)
            for i, delta in zip(base, shift, strict=True):
                cases.append(
                    dict(
                        **meta,
                        without=i,
                        with_item=i | (1 << j),
                        relative=np.expm1(delta[0]),
                        dd=delta[1],
                        win=delta[2],
                    )
                )
            scores.append(
                dict(
                    **meta,
                    added=(shift[:, 0] > EPS).sum(),
                    lost=(shift[:, 0] < -EPS).sum(),
                    safer=(shift[:, 1] < -EPS).sum(),
                    worse=(shift[:, 1] > EPS).sum(),
                    full_without=z.at[ALL ^ (1 << j), "gain"],
                    full=z.at[ALL, "gain"],
                    log_share=contributions[j, 0],
                    dd_share=contributions[j, 1],
                    win_share=contributions[j, 2],
                )
            )
    return dict(subsets=df, changes=pd.DataFrame(cases), marginal=pd.DataFrame(scores))


def variations(u, p):
    sources = [
        ("price", {}),
        ("events", dict(overrides=events(p, True))),
        ("age120", dict(age=120)),
        ("unlocked", dict(remove_locked=True)),
        ("delay1", {}),
    ]
    rows = []
    checks = []
    for name, extra in sources:
        ux = Universe(flow(p, **extra), shared=(u.a, u.q)) if extra else u
        d = int(name == "delay1")
        gate(ux, ALL, d)
        bits = masks(ux)
        portfolio = {
            k: ux.make("subset", keep=50, custom=lagged(v, d)) for k, v in bits.items()
        }
        for (s, e), mode in product(PERIODS, MODES):
            start = u.days.searchsorted(s)
            stop = u.days.searchsorted(e) if e else len(u.days)
            live = daily(portfolio["D"], s, mode, e or None)
            actual = np.flatnonzero(live.bought)
            assert len(actual) and actual.min() > 0
            at = actual + start - 1
            for k, item in portfolio.items():
                run = daily(item, s, mode, e or None)
                affected = lagged(bits[k], d)
                changes = affected != lagged(bits["D"], d)
                np.testing.assert_array_equal(
                    live[["sid", "sold", "bought"]], run[["sid", "sold", "bought"]]
                )
                rows.append(
                    dict(
                        source=name,
                        start=s,
                        stop=e,
                        mode=mode,
                        rule=k,
                        dates=affected[start:stop].sum(),
                        changed=changes[start:stop].sum(),
                        cuts=affected[at].sum(),
                        altered=changes[at].sum(),
                        **brief(item, s, mode, e or None),
                    )
                )
                if k == "D2" and s == G and mode == "matched":
                    for t in at[changes[at]]:
                        checks.append(
                            dict(
                                source=name,
                                signal=u.days[t],
                                buy=u.days[t + 1],
                                code=u.a.x.stocks[abs(int(item[0].p[t, 0]))],
                                D=lagged(bits["D"], d)[t],
                                D2=affected[t],
                            )
                        )
    return pd.DataFrame(rows), pd.DataFrame(checks)


def neighborhood(u):
    plan = candidate(u, "C")[1][0].p
    meta = []
    ids = []
    signals = []
    for w, h, c in product(WINDOWS, REFERENCE, CUTOFFS):
        state = masks(u, w, h, c)
        for tag in ("D", "D2"):
            ids.append((0, len(signals), 50, 0))
            signals.append(state[tag])
            meta.append((tag, w, h, c))
    index = pd.DataFrame(meta, columns=["rule", "wday", "hday", "level"])
    grid = Scan(
        u,
        (
            index,
            plan[None, :, :],
            np.asarray(signals),
            np.array(ids, np.int32),
            np.array([R25]),
        ),
    )
    pairs = []
    rows = []
    for (s, e), mode in product(PERIODS, MODES):
        results = grid.evaluate(s, e, mode)
        weights = results.iloc[::2].reset_index(drop=True)
        simple = results.iloc[1::2].reset_index(drop=True)
        assert len(weights) == len(simple) == 1950
        diff = (1 + simple.gain) / (1 + weights.gain) - 1
        dd = simple.dd - weights.dd
        row = dict(
            start=s,
            stop=e,
            mode=mode,
            n=len(simple),
            better=(diff > EPS).sum(),
            worse=(diff < -EPS).sum(),
            same=(abs(diff) <= EPS).sum(),
            safer=(dd < -EPS).sum(),
            deeper=(dd > EPS).sum(),
            mid=diff.median(),
            q10=diff.quantile(0.1),
            q90=diff.quantile(0.9),
        )
        for tag, part in (("D", weights), ("D2", simple)):
            for base, book in (("S", u.q[S]), ("C", candidate(u, "C"))):
                ref = brief(book, s, mode, e or None)
                more = part.gain > ref["gain"] + EPS
                safer = part.dd < ref["dd"] - EPS
                row[tag + "_" + base + "_more"] = more.sum()
                row[tag + "_" + base + "_both"] = (more & safer).sum()
                row[tag + "_" + base + "_safer"] = safer.sum()
            row[tag + "_median"] = part.gain.median()
            row[tag + "_dd"] = part.dd.median()
        rows.append(row)
        raw = (
            index.iloc[::2, 1:]
            .reset_index(drop=True)
            .assign(
                start=s,
                stop=e,
                mode=mode,
                D=weights.gain,
                D2=simple.gain,
                relative=diff,
                dd=dd,
            )
        )
        pairs.append(raw)
    return pd.DataFrame(rows), pd.concat(pairs, ignore_index=True)


def research():
    root = Path(__file__).resolve().parent
    assert (
        sha256(
            (root / "PARTS_PLAN.md").read_bytes().replace(b"\r\n", b"\n")
        ).hexdigest()
        == PIN
    )
    p = panel.restore(False)
    u = Universe(flow(p))
    result = marginal(u)
    result["simpler"], delta = variations(u, p)
    if not delta.empty:
        result["altered"] = delta
    result["paired"], result["component_days"] = neighborhood(u)
    old = pd.read_csv(root / "results/common_summary.csv")
    for row in result["paired"].itertuples():
        if row.stop:
            continue
        ref = old[
            (old.start == row.start)
            & (old["mode"] == row.mode)
            & (old.tag == "D")
            & (old.base == S)
        ]
        assert (
            len(ref) == 1
            and row.D_S_both == ref.both.iat[0]
            and row.D_S_more == ref.better.iat[0]
        )
    return result
