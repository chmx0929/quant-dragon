"""撤单确认、收盘竞价失败和最晚有效分钟变化。只对到期退出做撤换。"""

from __future__ import annotations
import numpy as np
from .guarded import History, RULE
from .calls import build, replay, SCENES, STAMP, ORIGINAL, info
from .config import DIRECT, CUT, states, write

VARIANTS = {
    "v4": ORIGINAL,
    "mature": (10, 25, -33, 0),
    "close_first": (7, 25, -33, 0),
    "close_second": (8, 25, -33, 0),
    "protect_loss": (9, 25, -33, -8),
    "protect_draw": (9, 25, -33, 9),
    "if_negative": (9, 25, -33, -1),
    "close_0": (7, 0, -33, 0),
    "close_50": (7, 50, -33, 0),
    "weak_price": (3, 50, 13, 0),
    "weak_location": (3, 0, -15, 0),
    "earnings": (3, 50, -3, 0),
}


def test():
    a = History()
    m = states(a.x)
    raw, _, code = build()
    assert code == STAMP
    rows, orders = [], []
    for s in (20190101, 20200101, 20220101, CUT, DIRECT):
        for name, policy in VARIANTS.items():
            for scene in SCENES:
                share = 0.5 * a.cool if name != "v4" else None
                f = replay(a.x, a.p, m, raw, policy, s, scene, share=share)
                if name == "mature" and scene in ("cert", "open", "direct"):
                    g = a.frame(s, RULE, "matched" if scene == "cert" else scene)
                    cols = (
                        "nav sold win held fraction order deferred bought gain".split()
                    )
                    np.testing.assert_allclose(f[cols], g[cols], rtol=1e-10, atol=1e-11)
                if (
                    s == 20200101
                    and scene == "cert"
                    and name
                    in ("close_first", "close_second", "protect_loss", "protect_draw")
                ):
                    for d, q in f[f.attempted > 0].iterrows():
                        code = a.x.stocks[abs(int(q.id))]
                        orders.append(
                            dict(
                                tag=name,
                                day=d,
                                code=code,
                                age=int(q.delay),
                                limit=q.limit,
                                price=q.sold_fen,
                                filled=q.call_fill,
                                observed=q.minute,
                                absent=q.absent,
                                coherent=q.path,
                                canceled=q.cancel,
                            )
                        )
                rows.append(dict(tag=name, scene=scene, start=s, **info(f)))
    z = write("call_backups", rows)
    write("call_orders", orders)
    print(
        z[(z.scene == "cert") & (z.start == 20200101)][
            [
                "tag",
                "n",
                "w",
                "gain",
                "dd",
                "attempted",
                "call_fill",
                "absent",
                "ambig",
                "deferred",
            ]
        ]
        .round(5)
        .to_string(index=False)
    )


if __name__ == "__main__":
    test()
