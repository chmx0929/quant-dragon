"""股日、同群、披露、纯价格归属的独立抽样与安慰剂对照。"""

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits
from ..settings import require
from . import panel, priority, links, independent
from .common import init, dump, table


def samples(a):
    p = a.p
    waves = a.waves
    book = independent.Peer(p, waves)
    rv = priority.residual(p)
    member, price = links.static_members(p)
    factors = pd.read_parquet(links.DIR / "filings.parquet").set_index("id")
    cr = np.full_like(price, np.nan)
    cr[1:] = (
        price[1:] / price[:-1]
        - p.market[1 : len(price), None] / p.market[: len(price) - 1, None]
    )
    n = both = dynamic = 0
    delta = 0.0
    checks = []
    for t0, end in links.blocks(p):
        frame = panel.block(a, t0, check=True)
        rows = frame.sample(50, random_state=33 + t0)
        for r in rows.itertuples():
            t, j = r.t, r.j
            c = p.codes[j]
            day = p.days[t]
            lock, mask = book.lock(t, j)
            strong, weak, count, *_ = book.status(t, j, lock)
            require(
                (lock, mask, count, strong, weak)
                == (r.wave, r.role, r.ng, bool(r.strong), bool(r.weak)),
                "角色或强弱不同",
            )
            require(np.isclose(r.r1, p.pct[t, j], rtol=1e-6, atol=1e-7), "日期价格错位")
            x = p.adj[t - 20 : t, j]
            if np.isfinite(x).all():
                require(
                    np.isclose((p.adj[t, j] / x.mean() - 1) * 100, r.ma20, atol=1e-5),
                    "均线包含当日",
                )
            n += 1
            if r.k >= 0:
                w = waves[lock]
                require(
                    w.confirmed < t and member[r.k, j] and j in w.members,
                    "同群候选不一致",
                )
                sample = []
                for other in w.members:
                    if other == j or not (
                        p.bounded[t, other]
                        and p.available[t, other]
                        and np.isfinite(p.ret[t, other])
                    ):
                        continue
                    if (
                        member[r.k, other]
                        and p.suitable[w.confirmed : t + 1, other].all()
                    ):
                        val = rv[t - 40 : t, [j, other]]
                        val = val[np.isfinite(val).all(axis=1)]
                        rho = np.corrcoef(val.T)[0, 1] if len(val) >= 32 else -2.0
                        sample.append(rho)
                require(len(sample) == r.same, "同一概念中的其他有效成员不一致")
                sample = sorted(sample, reverse=True) + [-2.0, -2.0]
                delta = max(delta, abs(sample[0] - r.rho1), abs(sample[1] - r.rho2))
                require(
                    bool(r.clear) == (t - w.confirmed <= 60 and sample[1] >= 0.35),
                    "联动强度错误",
                )
                if r.proof > 0:
                    proof = factors.loc[r.proof // 4]
                    require(
                        proof.code == c and proof.k == r.k and proof.announced < day,
                        "财报匹配错误",
                    )
                both += 1
            if r.dyn >= 0:
                a1 = rv[t - 60 : t, j]
                b = cr[t - 60 : t]
                use = np.isfinite(b).all(axis=0)
                value = (
                    (a1 - a1.mean())
                    @ ((b[:, use] - b[:, use].mean(axis=0)) / b[:, use].std(axis=0))
                    / a1.std()
                    / 60
                )
                winner = np.flatnonzero(use)[int(np.argmax(value))]
                require(
                    winner == r.dyn
                    and abs(r.rho60 - max(value)) < 1e-5
                    and abs(np.corrcoef(a1[-20:], b[-20:, winner])[0, 1] - r.rho20)
                    < 1e-5,
                    "纯价格分组使用错误区间",
                )
                dynamic += 1
        # 股、概念各自保持日序和边际分布。打乱概念收益与股票收益的日期配对。
        t = t0
        valid = p.available[t] & p.bounded[t] & np.isfinite(p.ret[t])
        for seed in range(6):
            cp = cr[t - 60 : t]
            if seed:
                cp = cp[np.random.default_rng(711 + seed * 10000 + t).permutation(60)]
            ids, s60, s20 = links.infer(60, rv[t - 60 : t], cp, valid)
            cids = np.where(ids >= 0)[0]
            hit = member[ids[cids], cids]
            strong = (s60[cids] >= 0.50) & (s20[cids] >= 0.35)
            checks.append(
                dict(
                    day=p.days[t],
                    seed=seed,
                    available=int(valid.sum()),
                    assigned=len(cids),
                    matches=int(hit.sum()),
                    strong=int(strong.sum()),
                    both=int((strong & hit).sum()),
                )
            )
    require(delta < 1.0e-5, "相关性检验未通过")
    check = pd.DataFrame(checks)
    table(links.DIR / "permuted.csv", check)
    doc = dict(n=n, static=both, dynamic=dynamic, error=delta)
    dump(links.DIR / "qa.json", doc)
    print(doc)
    print(check.groupby("seed").sum(numeric_only=True).to_string())


if __name__ == "__main__":
    init()
    with threadpool_limits(limits=1, user_api="blas"):
        samples(panel.assets(False))
