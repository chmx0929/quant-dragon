"""成交与成本时点反证。只在研究中加载封存账户，所有删单在原交易时钟下重算。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from research.multi_v4_20261220 import audit, metrics

from . import allocation, failures, pause, reports, reprice, risk, suite
from . import basis as b
from . import catalog as cat


def monthly(a, q, opts):
    rows = []
    starts = allocation.months(a.tape.day)
    # 只保留至少 242 个交易日的窗口。另列注册制启动日及直接证据启动日。
    starts = sorted(set([b.G, b.R, *starts[starts >= b.MAIN]]))
    t = a.tape
    for start in starts:
        if len(t.day) - t.day.searchsorted(start) < 242:
            continue
        for mode in ("matched", "joint"):
            if start < b.G and mode != "matched":
                continue
            for tag in failures.TRIAL:
                if cat.moving(tag, opts) and start < b.G:
                    continue
                g, _ = reports.view(a, q, opts, tag, start, mode)
                r = metrics.measure(g)
                rows.append(dict(tag=tag, mode=mode, origin=start, **r))
    return pd.DataFrame(rows)


def reveal(a, q):
    rows = []
    for tag in ("W", "K", "G", "K15W"):
        for remove in (0, 1, 2):
            events = np.zeros((len(a.tape.day), 2), np.int32)
            if remove:
                events[a.tape.day.searchsorted(pause.KNOWN[:remove]), 0] = -1
            g, d, _ = audit.verify(a, q[tag], b.G, shock=events)
            r = metrics.measure(g)
            h = d["trades"].query("20241201 <= buy < 20250315")
            rows.append(
                h.assign(
                    tag=tag,
                    remove=remove,
                    gain=r["gain"],
                    dd=r["dd"],
                    peak=r["peak"],
                    trough=r["trough"],
                )
            )
    return pd.concat(rows, ignore_index=True)


def run(a, f, q, opts):
    q, opts = cat.extend(q, opts, f)
    trades = suite.table("deals", "accounts")
    print("按日期拒单与共同中断。", flush=True)
    result = failures.dependence(a, q, opts, trades)
    result.update(failures.outages(a, q, opts, trades))
    result.update(reprice.perturb(a, opts))
    print("事后同风险和事前可操作留现。", flush=True)
    result.update(risk.relative(a, q, opts))
    result["starts"] = monthly(a, q, opts)
    result["chain"] = reveal(a, q)
    print("暂停新增反证。", flush=True)
    result.update(pause.run(a, q, opts))
    return result, {
        "sources",
        "gap",
        "fault_once",
        "neighbors",
        "starts",
        "risk_years",
        "pauses",
    }
