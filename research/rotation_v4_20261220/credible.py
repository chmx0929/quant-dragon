"""量价通过且有后期竞价依据。压低估值后固定方案复核，不从反证产生新候选。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from . import (
    auctionproof,
    batch,
    catalog,
    effects,
    history,
    inputs,
    resample,
    storage,
    stress,
    uncertainty,
)
from . import engine as e
from . import publication as pub


def strict(data):
    src = auctionproof.quotes(data)[1]["volume"]
    t = src.t
    # 上游只会在成交估算用到该列，不允许改变当晚信号、回看期或报价。
    t.bars[: data.lo(inputs.DIRECT), :, 12] = 0
    assert not np.shares_memory(t.bars, data.t.bars)
    return src


def outages(data, models):
    rng = np.random.default_rng(uncertainty.SEED + 1)
    draws = rng.random((uncertainty.N, len(data.days) - data.lo()))
    notes = []
    for pct in (5, 10, 20):
        trial = uncertainty.interruption(draws < pct / 100, data.lo(), "both")
        output = {k: batch.shocks(data, p, trial).to_numpy() for k, p in models.items()}
        for k, s in output.items():
            notes.extend(uncertainty.note(s, None, dict(rate=pct), k))
            for name in (*pub.CORE[:6], "L35_hold"):
                if name == k:
                    continue
                notes.extend(uncertainty.note(s, output[name], dict(rate=pct), k, name))
    return pd.DataFrame(notes)


def run(data):
    src = strict(data)
    chosen = auctionproof.policies(data)
    stats = storage.get("auctionproof", "summary")
    ref = stats[
        (stats.proof == "volume") & (stats["mode"] == "direct") & ~stats.reject_titles
    ].set_index("tag")
    who = storage.get("catalog", "overview").set_index("tag")
    plans = catalog.from_archive(who[who.type.isin(["freeze", "walk"])].index.to_list())
    plans.update(chosen)
    current = []
    pieces = []
    for k, p in plans.items():
        result = e.run(src, p)
        s = result[0]
        if k in chosen:
            np.testing.assert_allclose(
                s.to_numpy(), ref.loc[k, e.FIELDS].to_numpy(float), atol=1e-9
            )
            if k in pub.CORE:
                z = effects.attr(src, result).sum(1)
                for i in np.flatnonzero(abs(z) > 1e-14):
                    pieces.append(
                        dict(
                            tag=k,
                            signal=data.days[i],
                            buy=data.days[i + 1],
                            symbol=data.names[data.t.code[i]],
                            log=z[i],
                        )
                    )
        group = who.loc[k, "type"] if k in who.index else "checked"
        current.append(dict(tag=k, group=group, **s.to_dict()))
    core = {k: chosen[k] for k in pub.CORE}
    print("量价加撤代理", len(plans), flush=True)
    out = history.months(src, core)
    # 更早的窗口原数据未按这个后期证据划分，只保留当前研究主段。
    out = {
        k: a[(a.origin == inputs.FIRST)].reset_index(drop=True) for k, a in out.items()
    }
    u = resample.blocks(src, core)
    # 早期已屏蔽开盘，不再重复 direct 和 matched 完全相同的记录。
    out.update(
        {k: a[a["mode"] != "direct"].reset_index(drop=True) for k, a in u.items()}
    )
    print("收紧估价滚动核验", flush=True)
    return dict(
        **out,
        selected=pd.DataFrame(current),
        entries=pd.DataFrame(pieces),
        reject=outages(src, core),
        single=pd.concat(
            [stress.single(src, p, k) for k, p in core.items()], ignore_index=True
        ),
        omit=stress.omit(src, core),
        common=effects.common(src, core),
    )
