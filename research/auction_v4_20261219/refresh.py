"""只在已选首名上重看加入 T 日后同伴是否仍一致。所有新特征均无次日信息。"""

from __future__ import annotations

from copy import copy
import numpy as np
import pandas as pd

from research.regime_v4_20261219.signal_audit import independent
from research.regime_v4_20261219.panel import restore
from .config import HERE, filehash, STARTS, write, table, DIRECT
from .rebuild import PIN, cluster, measures, one_map
from .guarded import History, BASE
from .resilience import quick, compare
from .balance import MAIN


def approximation(a):
    # 早段无同口径完整历史主档和残差，使用已有有效行情计算，列出与 T−1 原值的偏差。
    p = restore(True)
    residual = independent(p)
    rows = []
    for i in np.flatnonzero((a.p[:, 0] != 0) & (a.days >= 20110101)):
        tag = a.x.stocks[abs(int(a.p[i, 0]))]
        j = p.codes.searchsorted(tag)
        assert p.codes[j] == tag and i >= 40
        prior = cluster(residual[i - 40 : i])
        nxt = cluster(residual[i - 39 : i + 1])
        old = one_map(prior, j)
        new = one_map(nxt, j)
        y = measures(p.f[i], nxt, p.valid[i])[j]
        x = p.f[i, j]
        rows.append(
            dict(
                day=p.days[i],
                code=tag,
                leader=a.p[i, 0] > 0,
                end=p.days[i - 1],
                updated=p.days[i],
                original=x[25],
                approx=prior[1][0, j, 1],
                old_size=len(old),
                new_size=len(new),
                retained=len(old & new),
                overlap=len(old & new) / max(1, len(old | new)),
                rho=y[25],
                change=y[25] - x[25],
                peer=y[28],
                peer3=y[29],
                wide=y[33],
            )
        )
    return write("peer_refresh_early", rows)


def gates(a, v):
    t = np.flatnonzero((a.p[:, 0] != 0) & (a.days >= 20110101))
    np.testing.assert_array_equal(v.day, a.days[t])
    np.testing.assert_array_equal(v.code, a.x.stocks[np.abs(a.p[t, 0]).astype(int)])
    np.testing.assert_array_equal(v.updated, v.day)
    np.testing.assert_array_equal(v.leader, a.p[t, 0] > 0)
    branches = {"both": np.ones(len(t), bool), "A": v.leader, "B": ~v.leader}
    flags = {
        "rho50": v.rho < 0.5,
        "no_two": v.new_size < 2,
        "same_pair": v.retained < 2,
        "unconfirmed": (v.new_size < 2)
        | v.peer.isna()
        | (v.peer <= 0)
        | (v.wide < 0.50),
        "new_group": v.retained == 0,
        "weak": (v.peer <= 0) | (v.peer3 <= 0) | (v.wide < 0.5),
        "retained_majority": 2 * v.retained < v.old_size,
        "rotation": 2 * v.retained < v.new_size,
        "shrinking": v.new_size < v.old_size,
    }
    for rho in (0.4, 0.45, 0.55, 0.6, 0.65, 0.7):
        flags[f"rho{int(round(rho * 100))}"] = v.rho < rho
    for diff in (-0.1, -0.05, -0.025, 0, 0.025, 0.05, 0.1):
        flags[f"change{diff}"] = v.change < diff
    for overlap in (0.1, 0.2, 0.25, 0.33, 0.4, 0.5, 2 / 3, 0.75):
        flags[f"overlap{overlap:.2f}"] = v.overlap < overlap
    for leg, scope in branches.items():
        for name, flag in flags.items():
            for rev in (False, True):
                index = np.zeros(len(a.days), bool)
                index[t] = np.asarray(scope) & (np.asarray(flag) ^ rev)
                yield leg, name, rev, index


def run():
    assert filehash(HERE / "REFRESH_PLAN.md") == PIN
    rows = []
    for early in (False, True):
        a = History(early)
        v = approximation(a) if early else table("peer_refresh")
        starts = STARTS[-1:] if early else STARTS[:-1]
        references = {
            (s, mode): a.run(s, BASE, mode)
            for s in starts
            for mode in ("matched", "direct", "miss")
        }
        for leg, name, rev, flag in gates(a, v):
            b = copy(a)
            for action in ("quarter", "half", "skip", "shade"):
                b.p = a.p.copy()
                if action == "skip":
                    b.p[flag, 0] = 0.0
                elif action == "shade":
                    b.p[flag, 1] -= 50.0
                else:
                    b.p[flag, 5:7] *= 0.5 if action == "half" else 0.75
                for (s, mode), r in references.items():
                    q = b.run(s, BASE, mode)
                    ref = quick(r)
                    cur = quick(q)
                    n = (r[:, 7].astype(bool) & flag[a.days.searchsorted(s) :]).sum()
                    rows.append(
                        dict(
                            leg=leg,
                            condition=name,
                            opposite=rev,
                            action=action,
                            start=s,
                            mode=mode,
                            changes=int(n),
                            **compare(ref, cur),
                        )
                    )
    u = pd.DataFrame(rows)
    # 明细归档固定对照，所有条件的开发和压力指标合并入总表。
    primary = [
        "rho50",
        "new_group",
        "retained_majority",
        "same_pair",
        "rotation",
        "shrinking",
        "unconfirmed",
        "change0",
        "overlap0.50",
    ]
    write("refresh_check", u[(~u.opposite) & u.condition.isin(primary)])
    results = []
    for index, g in u.groupby(["leg", "condition", "opposite", "action"]):
        modern = g[g.start >= 20170101]
        usual = modern[modern["mode"] == "matched"].set_index("start")
        main = usual.loc[MAIN]
        first = g[(g.start == 20110101) & (g["mode"] == "matched")].iloc[0]
        good = (modern.score_delta > 1e-10) & (modern.relative > 1e-10)
        results.append(
            dict(zip(("leg", "condition", "opposite", "action"), index))
            | dict(
                wins=int(good.sum()),
                tests=len(good),
                min_gain=modern.relative.min(),
                min_score=modern.score_delta.min(),
                max_extra_dd=modern.dd_delta.max(),
                mean_score=modern.score_delta.mean(),
                changes=main.changes,
                n=main.n,
                w=main.w,
                gain=main.gain,
                dd=main.dd,
                relative=main.relative,
                early=first.relative,
                tail=usual.loc[DIRECT].relative,
                tail_changes=usual.loc[DIRECT].changes,
            )
        )
    s = write("refresh", results)
    print("latest gains", s.wins.max(), len(s))
    print(
        s[
            s.action.eq("half")
            & ~s.opposite
            & s.leg.eq("A")
            & s.condition.isin(primary)
        ][["condition", "changes", "relative", "dd", "early", "tail", "tail_changes"]]
        .round(4)
        .to_string(index=False)
    )


if __name__ == "__main__":
    run()
