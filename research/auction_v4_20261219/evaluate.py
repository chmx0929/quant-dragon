"""先核验封签和开发段路径，再比较冻结候选及按年重新学习的完整账户。"""

from __future__ import annotations

import hashlib
import json

import numpy as np

from research.regime_v4_20261219 import engine
from .account import simulate
from .config import (
    OUT,
    CUT,
    DIRECT,
    PRIMARY,
    STARTS,
    ZERO,
    MODES,
    base,
    states,
    read,
    marked,
    filehash,
    rule_label,
    write,
)
from .select import rank, fingerprint, SHORT

SEAL = "48f116338ab1302f613af18d8319c6f61a955a2d7a454c901da37f39237c0b99"
FINAL = ["v4", "ref", "cost"]


def frozen(check=False):
    file = OUT / "decisions.json"
    assert filehash(file) == SEAL
    obj = json.loads(file.read_bytes())
    assert all(obj[k] == v for k, v in fingerprint().items())
    if check:
        x = read(until=CUT)
        m, p = states(x), base(x)
        assert x.days[-1] == obj["end"]
        for tag, r in obj["candidates"].items():
            for s in STARTS[:3]:
                for mode in PRIMARY:
                    f = simulate(x, r, s, mode=mode, p=p, m=m)
                    a = f[["nav", "order_id", "limit_sell", "sale"]].to_numpy("<f8")
                    assert (
                        hashlib.sha256(a.tobytes()).hexdigest()
                        == obj["paths"][tag][f"{s}_{mode}"]
                    )
    return {k: tuple(v) for k, v in obj["candidates"].items()}


def expanding(x):
    masks = {f"wf_{t}": np.zeros((len(x.days), 5), np.int64) for t in [*SHORT, "best"]}
    rows = []
    for y in range(2021, 2027):
        cut = y * 10000 + 101
        before = read(until=cut)
        rules, z, lens, _, _, value, covered, eligible, winners = rank(before, cut)
        if y == 2024:
            assert all(tuple(rules[i]) == frozen()[tag] for tag, i in winners.items())
        winners["best"] = (
            int(np.argmax(np.where(eligible, value, -np.inf))) if eligible.any() else 0
        )
        for k, v in masks.items():
            i = winners.get(k[3:], 0)
            r = rules[i]
            choose = x.days // 10000 == y
            assert x.days[choose].min() > before.days[-1]
            v[choose] = r
            rows.append(
                dict(
                    year=y,
                    train_end=before.days[-1],
                    tag=k,
                    policy=rule_label(r),
                    score=value[i],
                    nstarts=len(lens),
                    covered=covered.sum(),
                    eligible=eligible.sum(),
                    n=z[i, 0, 0, 2],
                    affected=z[i, 0, 0, 7],
                )
            )
    write("expanding", rows)
    return masks


def summary(f):
    c = marked(f)
    return dict(
        **c,
        touched=int(f.affected.sum()),
        quotes=int(f.offered.sum()),
        proposal=int(f.offered.sum() + ((f.affected == 1) & (f.action == 4)).sum()),
        ended=int(f.held.iloc[-1]),
        earlysale=int((f.passive * f.sold).sum()),
        firstmiss=int(((f.attempt == 1) & (f.deferred == 1)).sum()),
    )


def intervals(f):
    for yr in np.unique(f.index // 10000):
        yield dict(year=yr, **marked(f, yr * 10000 + 101, (yr + 1) * 10000 + 101))


def comparable(x, p, m, s, reference):
    pairs = {
        "matched": "matched",
        "direct": "direct_only",
        "tick": "bounded_tick",
        "late": "later",
        "locked": "locked",
        "adverse": "adverse",
        "strict_tick": "direct_bounded_tick",
    }
    rows = []
    for mode, original in pairs.items():
        a = (
            reference
            if mode == "matched"
            else simulate(x, ZERO, s, mode=mode, p=p, m=m)
        )
        b = engine.simulate(x, p, s, mode=original)
        assert a.index.equals(b.index)
        np.testing.assert_allclose(a[engine.LEDGER], b, atol=1e-11, rtol=1e-11)
        rows.append(
            dict(
                start=s,
                mode=mode,
                reference=original,
                days=len(b),
                columns=len(b.columns),
                maxerror=np.max(np.abs(a[b.columns].to_numpy() - b.to_numpy())),
            )
        )
    return rows


def compare():
    rules = frozen(check=True)
    results, annual, align, detail, stress = [], [], [], [], []
    for early in (False, True):
        x = read(early)
        p, m = base(x), states(x)
        active = rules.copy()
        if not early:
            active.update(expanding(x))
        for s in (STARTS[-1],) if early else STARTS[:-1]:
            z = simulate(x, ZERO, s, p=p, m=m)
            align.extend(comparable(x, p, m, s, z))
            for tag, r in active.items():
                lab = dict(tag=tag, start=s)
                for mode in MODES[:-1]:
                    f = simulate(x, r, s, mode=mode, p=p, m=m)
                    record = dict(**lab, mode=mode, **summary(f))
                    if mode not in PRIMARY:
                        if tag in FINAL or tag == "wf_best":
                            stress.append(record)
                        continue
                    results.append(record)
                    if s in (20200101, 20110101, CUT, DIRECT) and tag in [
                        *FINAL,
                        "wf_best",
                    ]:
                        for a in intervals(f):
                            annual.append(dict(**lab, mode=mode, **a))
                    if s in (20200101, DIRECT) and mode == "matched" and tag in FINAL:
                        for d, row in f[(f.id != 0) | (f.order_id != 0)].iterrows():
                            detail.append(
                                dict(
                                    **lab,
                                    day=d,
                                    symbol=x.stocks[abs(int(row.id))],
                                    plan=x.stocks[abs(int(row.order_id))],
                                    **row.to_dict(),
                                )
                            )
    write("alignment", align)
    write("annual", annual)
    write("ledger", detail)
    write("shocks", stress)
    z = write("comparison", results)
    show = z[(z.tag.isin([*FINAL, "wf_best"])) & (z["mode"] == "matched")]
    print(
        show[["tag", "start", "w", "n", "gain", "dd", "touched", "deferred", "score"]]
        .round(4)
        .to_string(index=False)
    )


if __name__ == "__main__":
    compare()
