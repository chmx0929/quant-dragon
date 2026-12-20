"""只在 2024 年以前的交易账上选第一批参数。此步骤先于晚期复核。"""

import hashlib
import json

import numpy as np

from .config import (
    OUT,
    HERE,
    CUT,
    PRIMARY,
    FIXED,
    FAMILIES,
    STARTS,
    base,
    states,
    read,
    canonical,
    filehash,
    grid,
    rule_label,
    write,
)
from .account import batches, simulate

SOURCES = ("PLAN.md", "config.py", "account.py", "select.py")
SHORT = ("ref", "cost", "pass", "wait")


def fingerprint():
    return {
        "files": {n: filehash(HERE / n) for n in SOURCES},
        "grid": hashlib.sha256(grid().astype("<i8").tobytes()).hexdigest(),
    }


def score(z, days):
    return (
        np.log(z[..., 0]) * 242 / days[None, :, None]
        + 0.65 * ((z[..., 3] + 5) / (z[..., 2] + 10) - 0.5)
        - 0.8 * z[..., 1]
    )


def rank(x, until):
    starts = [s for s in STARTS[:3] if s // 10000 + 2 <= until // 10000]
    assert starts and until <= int(x.days[-1]) + 10000
    rules = grid()
    result, lengths = batches(
        x, base(x), states(x), rules, [(s, until) for s in starts], PRIMARY
    )
    # 不把不具备早年直接竞价证据时的日线边界优势用来选参数。
    z = result[:, :, :2, :]
    delta = score(z, lengths)
    delta -= delta[:1].copy()
    average = delta.mean(axis=(1, 2))
    std = delta.std(axis=(1, 2))
    gain = average - 0.5 * std
    coverage = np.array([12, 6, 3][: len(starts)])
    covered = (z[:, :, :, 7] >= coverage[None, :, None]).all(axis=(1, 2))
    eligible = (
        covered
        & (z[:, :, :, 2] >= 0.8 * z[:1, :, :, 2]).all(axis=(1, 2))
        & (delta[:, :2] >= -1e-12).all(axis=(1, 2))
        & (gain > 1e-10)
    )
    selected = {}
    for family, tag in enumerate(SHORT, start=1):
        mask = (rules[:, 0] == family) & eligible
        if np.any(mask):
            # 完全同分时预先按网格次序裁决。无门槛优先，然后持仓条件、市场条件。
            selected[tag] = int(np.argmax(np.where(mask, gain, -np.inf)))
    return rules, result, lengths, average, std, gain, covered, eligible, selected


def dev():
    x = read(until=CUT)
    assert x.days[-1] < CUT
    rules, z, length, average, std, value, covered, eligible, winners = rank(x, CUT)
    summary = []
    shortlist = set(winners.values()) | {
        i for i, r in enumerate(rules) if tuple(r) in FIXED.values()
    }
    for i, r in enumerate(rules):
        row = dict(
            i=i,
            family=FAMILIES[r[0]],
            policy=rule_label(r),
            covered=bool(covered[i]),
            eligible=bool(eligible[i]),
            mean=average[i],
            dispersion=std[i],
            value=value[i],
            finalist=i in shortlist,
        )
        for j, s in enumerate(STARTS[:3]):
            v = z[i, j, 0]
            yr = str(s)[:4]
            row.update(
                {
                    f"{yr}_{t}": v[k]
                    for t, k in zip(
                        ("nav", "dd", "n", "w", "affected", "delays"),
                        (0, 1, 2, 3, 7, 9),
                    )
                }
            )
        summary.append(row)
    write("development", summary)
    selected = {
        **FIXED,
        **{tag: tuple(map(int, rules[i])) for tag, i in winners.items()},
    }
    details = []
    paths = {}
    p, m = base(x), states(x)
    for tag, r in selected.items():
        i = int(np.flatnonzero((rules == r).all(axis=1))[0])
        paths[tag] = {}
        for j, s in enumerate(STARTS[:3]):
            for mode, k in zip(PRIMARY, range(3)):
                a = z[i, j, k]
                f = simulate(x, r, s, mode=mode, p=p, m=m)
                np.testing.assert_allclose(
                    a,
                    [
                        f.nav.iloc[-1],
                        f.drawdown.max(),
                        f.sold.sum(),
                        f.win.sum(),
                        f.order.sum(),
                        f.bought.sum(),
                        f.held.sum(),
                        f.affected.sum(),
                        f.offered.sum() + int(r[0] == 4) * f.affected.sum(),
                        f.deferred.sum(),
                    ],
                    rtol=1e-11,
                    atol=1e-12,
                )
                details.append(
                    dict(
                        tag=tag,
                        policy=rule_label(r),
                        start=s,
                        mode=mode,
                        gain=a[0] - 1,
                        dd=a[1],
                        n=a[2],
                        w=a[3],
                        win=a[3] / a[2],
                        touched=a[7],
                        delays=a[9],
                        value=value[i],
                    )
                )
                paths[tag][f"{s}_{mode}"] = hashlib.sha256(
                    f[["nav", "order_id", "limit_sell", "sale"]]
                    .to_numpy("<f8")
                    .tobytes()
                ).hexdigest()
    write("shortlist", details)
    frozen = dict(
        **fingerprint(),
        candidates=selected,
        paths=paths,
        n=len(rules),
        end=int(x.days[-1]),
    )
    data = (canonical(frozen) + "\n").encode()
    path = OUT / "decisions.json"
    if path.exists():
        assert json.loads(path.read_bytes()) == json.loads(data), (
            "候选已冻结，禁止用重算结果改写"
        )
    else:
        path.write_bytes(data)
    print(
        fingerprint(),
        len(rules),
        sum(covered),
        sum(eligible),
        selected,
        hashlib.sha256(data).hexdigest(),
        flush=True,
    )


if __name__ == "__main__":
    dev()
