"""按同日同股对齐单仓，解释固定参数时收益变化的具体来源。"""

import numpy as np
import pandas as pd

from . import events
from .settings import OUT, check, csv, require

CORE = ("online", "joint_fin", "joint")


def read(mode, name):
    return pd.read_csv(
        OUT / f"{mode}_{name}.csv",
        dtype={k: str for k in ("signal", "entry", "exit", "exit_signal", "day")},
    )


def trades(mode):
    a = read(mode, "orders")
    return a[a.net.notna()].set_index(["signal", "code"])


def compare(mode):
    base, new = trades("online"), trades(mode)
    left = base.index.difference(new.index)
    right = new.index.difference(base.index)
    both = base.index.intersection(new.index)
    require(
        np.allclose(base.loc[both, "net"], new.loc[both, "net"], rtol=0, atol=1e-12)
        and base.loc[both, "exit"].equals(new.loc[both, "exit"]),
        "同股同信号不同出场",
    )
    result = []
    for kind, d in [
        ("common", new.loc[both]),
        ("removed", base.loc[left]),
        ("added", new.loc[right]),
    ]:
        result.append(
            dict(
                mode=mode,
                kind=kind,
                n=len(d),
                w=(d.net > 1e-12).sum(),
                mean=d.net.mean(),
                log_contribution=np.log1p(d.net).sum(),
                growth=(1 + d.net).prod(),
                max=d.net.max(),
                min=d.net.min(),
            )
        )
    ratio = result[2]["growth"] / result[1]["growth"]
    expected = read(mode, "nav").nav.iloc[-1] / read("online", "nav").nav.iloc[-1]
    require(abs(ratio - expected) < 1e-10, "逐笔分解不符")
    return result


def funnel(d, obs, mode):
    # 固定个股条件先行。每层都在同一条股票与概念的关系上串联，不跨概念拼条件。
    keep = events.stock0(d) & d["tail"].le(0.75) & d.pct.gt(5.5) & d.pct.le(9.5)
    pool = d[keep].copy()
    pool["rid"] = pool.index
    history = []
    reasons = pd.Series("", index=pool.index, dtype=object)

    def stage(name, identifiers):
        left = reasons.eq("")
        missing = left & ~reasons.index.isin(identifiers)
        reasons[missing] = name
        after = pool[reasons.eq("")]
        history.append(
            dict(
                mode=mode,
                stage=name,
                removed=int(missing.sum()),
                retained=len(after),
                days=after.day.nunique(),
                codes=after.code.nunique(),
            )
        )

    stage("个股与涨幅入围", pool.index)
    if mode == "online":
        stage("原行业与概念条件", d.index[d.online])
    else:
        edges = pd.read_parquet(OUT / "joint_edges_base.parquet")
        e = edges[edges.rid.isin(pool.index)].copy()
        stage("在清洗后的概念内", e.rid)
        e = e[e.link]
        stage("价格群有同概念同伴", e.rid)
        if mode == "joint_fin":
            v = pd.read_parquet(OUT / "financial_ranks.parquet")
            e = e.merge(
                v[["rid", "k", "is_main", "is_front"]],
                on=["rid", "k"],
                validate="one_to_one",
            )
            stage("可核验的财报分项", e.rid)
            e = e[e.is_main | e.is_front]
            stage("主营或分项收入领先", e.rid)
        else:
            e = e[e.qualified]
            stage("主营或市值前列且简介支持", e.rid)
        e = e[e.liquid & e.regular & (e.bull | ~e.market)]
        stage("概念量价中的价格条件", e.rid)
        e = e[e.flow]
        stage("概念量价中的成交条件", e.rid)
        e = e[e.gain >= 0]
        stage("个股自概念低点非负", e.rid)
        q = pd.read_parquet(OUT / f"chosen_base_{mode}.parquet")
        require(
            set(pool.index[reasons.eq("")]) == set(pool.index.intersection(q.index)),
            "漏斗与逐股记录不一致",
        )
    stage("剔除弹性或小弟弱", np.flatnonzero((obs.flags[:, 0] & 512) == 0))
    candidates = read(mode, "candidates")

    def keys(frame, day):
        return set(zip(frame[day], frame.code))

    require(
        keys(pool[reasons.eq("")], "day") == keys(candidates, "day"), "固定候选未对齐"
    )

    def acc(name, frame, day):
        ok = keys(frame, day)
        stage(
            name,
            [
                i
                for i in pool.index[reasons.eq("")]
                if (d.at[i, "day"], d.at[i, "code"]) in ok
            ],
        )

    acc("当晚排第一", candidates[candidates["first"]], "day")
    orders = read(mode, "orders")
    acc("收盘空仓可计划", orders, "signal")
    acc("次日开盘可成交", orders[orders.entry.notna()], "signal")
    acc("已经平仓", orders[orders.net.notna()], "signal")
    result = pool[["day", "code", "name", "pct", "sector"]].copy()
    result[mode] = reasons.where(reasons != "", "已平仓")
    return history, result.set_index(["day", "code"])


def audit_lost(frame, mode):
    src = trades("online")
    indexed = frame[[mode]].rename_axis(["signal", "code"])
    z = src[["name", "theme", "entry", "exit", "net"]].join(
        indexed, validate="one_to_one"
    )
    require(
        z[mode].notna().all()
        and len(z) == len(src)
        and z[mode].eq("已平仓").sum()
        == len(src.index.intersection(trades(mode).index)),
        "原成交缺漏斗解释",
    )
    z = z.rename(columns={mode: "stage"}).sort_values("net", ascending=False)
    csv(mode + "_account_bridge.csv", z.reset_index())
    result = (
        z.groupby("stage")
        .agg(
            n=("net", "size"),
            wins=("net", lambda s: (s > 1e-12).sum()),
            best=("net", "max"),
            worst=("net", "min"),
            growth=("net", lambda s: (1 + s).prod()),
        )
        .reset_index()
    )
    result["mode"] = mode
    return result


def main():
    check()
    a = events.assets()
    events.with_book(a, "base")
    channels = []
    records = []
    attribution = []
    stages = []
    for mode in CORE:
        step, f = funnel(a.df, a.obs, mode)
        stages.extend(step)
        if mode != "online":
            attribution.extend(compare(mode))
            records.append(audit_lost(f, mode))
        channels.append(f if mode == "online" else f[[mode]])
    csv("candidate_bridge.csv", pd.concat(channels, axis=1).reset_index())
    csv("stages.csv", pd.DataFrame(stages))
    csv("exclusions.csv", pd.concat(records))
    csv("attribution.csv", pd.DataFrame(attribution))
    print(pd.DataFrame(attribution).round(5).to_string(index=False), flush=True)
    print(pd.concat(records).round(4).to_string(index=False), flush=True)


if __name__ == "__main__":
    main()
