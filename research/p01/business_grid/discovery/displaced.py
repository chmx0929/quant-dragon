"""历史名单敏感性。把多头额外交易与非多头日占仓差异逐笔分开。"""

import json
import pandas as pd
import numpy as np
from ..settings import require
from .observed_bull import DIR
from .common import init, digest, dump, table


def pairs(base, variant):
    keys = ["signal", "code"]
    left = base.set_index(keys)
    right = variant.set_index(keys)
    require(left.index.is_unique and right.index.is_unique, "重复成交")
    shared = left.index.intersection(right.index)
    require(
        np.array_equal(
            left.loc[shared, ["entry", "exit"]], right.loc[shared, ["entry", "exit"]]
        )
        and np.allclose(
            left.loc[shared, "net"], right.loc[shared, "net"], atol=1e-12, rtol=1e-12
        ),
        "共同交易价格时点变化",
    )
    common = left.loc[shared].reset_index().assign(effect="共同")
    added = right[~right.index.isin(shared)].reset_index()
    added["effect"] = np.where(added.bull, "多头新增", "非多头新增")
    gone = left[~left.index.isin(shared)].reset_index().assign(effect="原有未成交")
    changed = pd.concat([gone, added], ignore_index=True)
    rivals = []
    for row in changed.itertuples():
        other = variant if row.effect == "原有未成交" else base
        busy = other[(other.entry <= row.signal) & (other.exit > row.signal)]
        require(len(busy) <= 1, "单仓出现同时持有")
        rivals.append(
            (busy.code.iat[0], busy.entry.iat[0], busy.exit.iat[0])
            if len(busy)
            else ("", "", "")
        )
    changed[["held", "held_entry", "held_exit"]] = pd.DataFrame(
        rivals, index=changed.index, columns=list("abc")
    )
    return pd.concat([common, changed], ignore_index=True)


def main():
    init()
    meta = json.loads((DIR / "audit.json").read_bytes())
    for f in ("orders.parquet", "comparison.csv"):
        require(meta["hashes"][f] == digest(DIR / f), "还原交易数据变化")
    q = pd.read_parquet(DIR / "orders.parquet")
    trades = q[q.entry.ne("")].copy()
    require(trades.exit.ne("").all(), "期末在仓需单列估值")
    scores = pd.read_csv(DIR / "comparison.csv").set_index(["algo", "begin"])
    records = []
    details = []
    for year, b in trades.groupby("begin"):
        base = b[b.algo.eq("online")]
        for name, h in b.groupby("algo"):
            if name in ("online", "recent_priority", "industry_priority"):
                continue
            path = pairs(base, h)
            check = path[path.effect != "原有未成交"]
            require(
                np.isclose(
                    (1 + check.net).prod(),
                    scores.loc[(name, year), "equity"],
                    atol=1e-10,
                    rtol=1e-10,
                )
                and len(check) == scores.loc[(name, year), "n"],
                "分解结果与实际不一致",
            )
            path["variant"] = name
            details.append(path)
            for typ, data in path.groupby("effect"):
                records.append(
                    dict(
                        begin=year,
                        variant=name,
                        effect=typ,
                        n=len(data),
                        w=int(data.net.gt(0).sum()),
                        gross=float((1.0 + data.net).prod()),
                        blocked=int(data.held.fillna("").ne("").sum()),
                    )
                )
    table(DIR / "effects.csv", pd.DataFrame(records))
    table(DIR / "effects_trades.csv", pd.concat(details, ignore_index=True))
    dump(
        DIR / "attribution.json",
        dict(
            files={
                k: digest(DIR / k)
                for k in ("audit.json", "effects.csv", "effects_trades.csv")
            }
        ),
    )
    print(
        pd.DataFrame(records)
        .query("begin==2025 and variant=='ext_any_1'")
        .to_string(index=False)
    )


if __name__ == "__main__":
    main()
