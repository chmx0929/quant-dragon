"""从历史观察而非整期汇总表独立重建名次、比例，逐日核对拟单和账户。"""

import sys
from unittest.mock import patch
import numpy as np
import pandas as pd
from . import (
    guarded,
    nested,
    period_bank as pb,
    pilots,
    rank_exposure as re,
    rank_records as rec,
    rank_switch as rs,
    roster_semantics,
)
from .common import init, dump, table, digest
from ..settings import require

DIR = rs.DIR.parent / "review"
QUOTAS = (24, 0, 9252)


def aggregate(history, kinds):
    n, w, nav, dd = np.moveaxis(history, -1, 0)
    valid = np.min(n, axis=0) >= 4
    score = (
        np.log(np.where(nav > 0, nav, 1)) / np.log(2)
        + (10 * w - 5 * n) / (n + 20)
        - 10 * dd
    )
    gap = score[1] - score[0]
    diffs = np.where(np.abs(gap) <= 1e-10, 0.5, gap > 0)
    ratios = []
    used = {}
    for kind in "SCR":
        ok = valid & (kinds == kind)
        used[kind] = int(ok.sum())
        if ok.any():
            ratios.append(
                [diffs[ok].mean(), (score[0, ok] > 0).mean(), (score[1, ok] > 0).mean()]
            )
    a, b, c = np.mean(ratios, axis=0) if ratios else [np.nan] * 3
    return dict(
        share=a,
        first_good=b,
        second_good=c,
        second=bool(a > 0.5),
        positive=c if a > 0.5 else b,
        **used,
    )


def clock():
    meta = pd.read_csv(nested.read(rec.DIR, "methods.csv"))
    with np.load(nested.read(rec.DIR, "marks.npz")) as f:
        days = np.r_[f["prior"], f["days"]]
        starts = f["signal"]
        through = f["observed"]
        stops = f["stops"]
        raw = f["values"][:, :, :, 0]
    kinds = meta.kind.to_numpy()
    result = []
    for i, (first, cutoff, end) in enumerate(zip(starts, through, stops, strict=True)):
        require(
            (not end and not cutoff) or (0 < end and days[end - 1] == cutoff <= first),
            "观察日错位",
        )
        if end < 480:
            require(not raw[:, :, i].any(), "历史未满480日")
        result.append(
            dict(
                update=first,
                through=cutoff,
                start=days[end - 480] if end >= 480 else "",
                **aggregate(raw[:, :, i], kinds),
            )
        )
    out = pd.DataFrame(result)
    reference = pd.read_csv(re.DIR / "evidence.csv", dtype={"signal": str})
    q = reference[reference.width == 480]
    require(
        np.array_equal(q.signal, out["update"])
        and np.array_equal(q.second, out.second)
        and np.allclose(
            q[["share", "当选名次"]],
            out[["share", "positive"]],
            atol=1e-12,
            rtol=1e-12,
            equal_nan=True,
        ),
        "独立统计的切换条件改变",
    )
    return out


def permissions(b, calendar):
    slots = []
    names = {"r44664": "r44665"}
    dt = pd.DataFrame(dict(signal=b.dates))
    m = calendar.set_index("update")
    dt["update"] = dt.signal.where(dt.signal.isin(m.index)).ffill()
    daily = dt.join(m, on="update", validate="many_to_one")
    require(
        (daily["update"] <= daily.signal).all()
        and (daily.through <= daily.signal).all(),
        "提前切换",
    )
    for sub in ("continuity/review", "regime/review"):
        slots.append(pd.read_parquet(nested.read(guarded.DIR / sub, "signals.parquet")))
    both = pd.concat(slots, ignore_index=True).rename(columns={"positive": "rising"})
    all_rows = []
    for ix, plan in enumerate(rs.BASE):
        rows = both[both.algo == names.get(plan, plan)].copy()
        rows["position"] = 1 + rows.slot
        x = daily.assign(position=daily.second.astype(int) + 1).merge(
            rows, on=["signal", "position"], validate="one_to_one"
        )
        require(
            len(x) == len(dt) and (x.as_of < x.signal).all(), "无法确认买点的观察时间"
        )
        x["plan"] = plan
        x["id"] = ix
        all_rows.append(x.drop(columns=["slot", "algo"]))
    return pd.concat(all_rows, ignore_index=True)


def audit(b):
    calendar = clock()
    signals = permissions(b, calendar)
    x = rs.DIR / "recent"
    summary = re.DIR / "recent"
    source = pd.read_parquet(nested.read(x, "orders.parquet"))
    h = pd.read_parquet(nested.read(x, "daily.parquet"))
    result = pd.read_parquet(nested.read(summary, "scores.parquet"))
    comparisons = result[result.scheme.isin(QUOTAS)].copy()
    daily = []
    orders = []
    for v in comparisons.itertuples():
        logs = signals[signals.id == v.id].set_index("signal")
        period = h[(h.id == v.id) & (h.begin == v.begin)]
        q = source[(source.id == v.id) & (source.begin == v.begin)].copy()
        a = logs.loc[period.day]
        quota = np.where(
            a.positive > (0.5 if v.scheme == 0 else 0.25) + 1e-12, 1.0, 0.5
        )
        if v.scheme == 9252:
            quota[:] = 1
        require(np.array_equal(a.index, period.day), "交易日历错误")
        # 不查看次日能否买入，逐日在当晚检查该有的订单。成交后仅在实际卖出的当晚恢复。
        open_days = set(q.exit)
        entry_days = set(q.entry)
        held = False
        wanted = []
        for d, row in zip(period.day, a.itertuples(), strict=True):
            if d in entry_days:
                require(not held, "开盘换仓")
                held = True
            if d in open_days:
                require(held, "空仓卖出")
                held = False
            if not held and row.enabled and row.j >= 0:
                wanted.append((d, row.expert, row.code, row.j))
        actual = q[["signal", "expert", "code", "j"]]
        require(
            wanted == list(actual.itertuples(index=False, name=None)),
            f"拟单遗漏或存在偷看 {v.id} {v.begin}",
        )
        balance = re.independent(period, q, quota)
        require(
            np.isclose(balance.nav.iat[-1], v.equity, rtol=1e-11, atol=1e-11)
            and np.isclose(
                1 - (balance.nav / balance.nav.cummax()).min(),
                v.dd,
                rtol=1e-11,
                atol=1e-11,
            )
            and v.n == q.exit.ne("").sum()
            and v.w == q.loc[q.exit.ne(""), "net"].gt(1e-12).sum(),
            "绩效不一致",
        )
        label = v.plan + "_" + str(v.scheme)
        balance = balance.assign(
            day=period.day.to_numpy(),
            quota=quota,
            algo=label,
            n=period.n.to_numpy(),
            w=period.w.to_numpy(),
            id=v.id,
            scheme=v.scheme,
            begin=v.begin,
        )
        detail = q.drop(columns=["position", "algo"]).merge(
            a.assign(quota=quota).reset_index(),
            on=["signal", "id", "expert", "code", "j", "plan"],
            validate="one_to_one",
        )
        require(len(detail) == len(q), "拟单不能关联观察日")
        detail["account_return"] = detail.net * detail.quota
        daily.append(balance)
        orders.append(detail.assign(algo=label, scheme=v.scheme))
    comparisons["algo"] = comparisons.plan + "_" + comparisons.scheme.astype(str)
    trades = pd.concat(orders, ignore_index=True)
    targets = {
        "orders.parquet": trades,
        "daily.parquet": pd.concat(daily, ignore_index=True),
        "calendar.csv": calendar,
        "signals.parquet": signals,
        "comparison.csv": comparisons,
        "templates.csv": pilots.attributes(b),
    }
    for f, v in targets.items():
        table(DIR / f, v)
    proof = pilots.check_proofs(b.a, trades, DIR)
    stats = dict(
        coverage=len(signals),
        proposals=len(trades),
        unique=len(proof),
        direct=int(proof.verified.sum()),
        files={s: digest(DIR / s) for s in (*targets, "ledger.csv", "proof.parquet")},
    )
    dump(DIR / "audit.json", stats)
    print(stats["coverage"], len(trades), len(proof), stats["direct"], flush=True)


def main():
    init()
    if "review" in sys.argv:
        with patch.object(roster_semantics.roster_audit, "outpath", lambda _: DIR):
            roster_semantics.review("ranks")
        return
    with pb.assets(False) as b:
        audit(b)


if __name__ == "__main__":
    main()
