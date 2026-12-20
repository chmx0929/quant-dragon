"""对事后发现的突破同伴留存折价继续反证。早期只有近似残差，另行列出。"""

from __future__ import annotations
from copy import copy
import numpy as np

from .config import STARTS, DIRECT, write, table
from .guarded import History, BASE
from .balance import MAIN
from .resilience import compare, quick
from .penetration import stricter, iter_fills


def apply(a, raw, threshold=1 / 3, bp=50):
    b = copy(a)
    b.p = a.p.copy()
    t = a.days.searchsorted(raw.day)
    # 用集合交集和并集的整数计算，不对 1/3 附近的浮点近似阈值敏感。
    union = raw.old_size + raw.new_size - raw.retained
    keep = (raw.retained >= union * threshold - 1.0e-10) & (~raw.leader) & (union > 0)
    idx = t[keep]
    assert (b.p[idx, 0] < 0).all()
    b.p[idx, 1] -= bp
    return b


def study():
    tests, evidence, pressure, events = [], [], [], []
    for early in (False, True):
        table_name = "peer_refresh_early" if early else "peer_refresh"
        raw = table(table_name)
        a = History(early)
        b = apply(a, raw)
        for s in STARTS[-1:] if early else STARTS[:-1]:
            for mode in (
                "matched",
                "direct",
                "open",
                "miss",
                "tick",
                "late",
                "adverse",
            ):
                orig = a.run(s, BASE, mode)
                ref = quick(orig)
                for threshold in (0.20, 0.25, 0.3, 1 / 3, 0.36, 0.4, 0.5, 0.6, 0.75):
                    for shift in (25, 40, 50, 60, 75):
                        v = apply(a, raw, threshold, shift)
                        f = v.run(s, BASE, mode)
                        tests.append(
                            dict(
                                start=s,
                                mode=mode,
                                threshold=threshold,
                                bp=shift,
                                **compare(ref, quick(f)),
                            )
                        )
            if early or s not in (MAIN, DIRECT):
                continue
            g = b.frame(s, BASE)
            base = a.frame(s, BASE)
            for day, y in g[g.bought > 0].iterrows():
                j = int(y.src)
                if b.p[j, 1] == a.p[j, 1]:
                    continue
                hits = list(iter_fills(b, day, y))
                evidence.extend(
                    dict(start=s, old=base.loc[day, "px1"], **info) for info in hits
                )
                if any(not v["opening"] for v in hits):
                    shock = np.zeros((len(b.days), 3))
                    shock[j + 1, 0] = 1.0
                    q = b.run(s, BASE, shock=shock)
                    events.append(
                        dict(
                            start=s,
                            day=day,
                            signal=b.days[j],
                            **compare(quick(base.to_numpy()), quick(q)),
                        )
                    )
            for kind, level in (
                ("bars", 2),
                ("bars", 3),
                ("bars", 5),
                ("fen", 1),
                ("fen", 2),
                ("fen", 3),
                ("bp", 25),
                ("bp", 50),
            ):
                x, fail = stricter(a, s, BASE, kind, level)
                y, more = stricter(b, s, BASE, kind, level)
                pressure.append(
                    dict(
                        start=s,
                        kind=kind,
                        level=level,
                        baseline=len(fail),
                        failed=len(more),
                        **compare(quick(x.to_numpy()), quick(y.to_numpy())),
                    )
                )
    write("overlap_orders", evidence)
    write("overlap_stress", pressure)
    write("overlap_lost", events)
    v = write("overlap", tests)
    print(
        v[(v.start == MAIN) & (v["mode"] == "matched")]
        .pivot(index="threshold", columns="bp", values="relative")
        .round(4)
        .to_string()
    )


if __name__ == "__main__":
    study()
