"""离线复算协议。源数据来自已核验的同一批原件，旧报告只用于事后断言。"""

from __future__ import annotations

import gc
from dataclasses import dataclass
from time import monotonic

import numpy as np
import pandas as pd

from . import (
    blend,
    counterfactual,
    execution,
    inference,
    joint,
    metrics,
    paired,
    priority,
    risk,
    robust,
    roster,
    search,
    second,
    tilts,
    timing,
    universe,
)
from .rules import ACT, FILTER, SIDE


@dataclass
class Study:
    a: universe.Source
    f: pd.DataFrame
    earlier: universe.Source
    orders: dict
    focus: dict
    anchors: dict
    tables: dict

    def include(self, group):
        assert not self.tables.keys() & group.keys()
        self.tables.update(group)
        gc.collect()


def vocabulary(q, f):
    rows = []
    for k, rule in q.items():
        for d, r in rule.items() if isinstance(rule, dict) else [(0, rule)]:
            risk, factor, sign, level = tilts.decode(r.weight, f)
            rows.append(
                dict(
                    tag=k,
                    effective=d,
                    **r._asdict(),
                    risk=ACT[r.gate],
                    sizing=risk,
                    factor_name=factor,
                    tilt=sign,
                    level=level,
                    extra_gate=ACT[r.second_gate] if r.second_gate != -1 else "parent",
                    guard=FILTER[r.test],
                )
            )
    return pd.DataFrame(rows)


def first(skip_witness=False):
    universe.check_plan()
    t0 = monotonic()
    p = universe.panel.restore()
    lab = universe.Lab.from_panel(p)
    signals = timing.original(p, lab)
    a = universe.build(p, lab)
    s = signals["signals"]
    np.testing.assert_array_equal(a.tape.skip, s.signal_K)
    np.testing.assert_array_equal(a.tape.weak, s.signal_D2)
    np.testing.assert_array_equal(a.tape.calm, s.calm)
    np.testing.assert_array_equal(a.meta.S_cut, s.signal_half_steady)
    tables = {
        "signals": a.meta,
        "minute_source": a.audit,
        "clock_signals": s,
        "clock_orders": signals["orders"],
    }
    print("六个基准和市场门复核完成。计算同晚两股对照。", flush=True)
    other = second.candidate(a, p)
    tables.update(second.run(a, other))
    del lab, p, other
    past = universe.source(True)
    witness = timing.Witness()
    core, ix = search.execute(a.tape, witness.hook("Base"))
    tables.update(core)
    base = search.select(ix)
    additional, ex = priority.choose(a.tape, witness.hook("Priority"))
    tables.update(additional)
    print("因子和双仓联动。", round(monotonic() - t0, 1), flush=True)
    f = tilts.factors(a)
    a = tilts.append(a, f)
    early = tilts.append(past, tilts.factors(past, True))
    z = {**roster.FIXED, **base, **ex}
    factor, tilted = tilts.execute(a, f, {k: z[k] for k in roster.ADD})
    tables.update(factor)
    results, rules = joint.run(a, f, witness=witness)
    tables.update(results)
    q, anchors = roster.assemble(base, ex, tilted, rules)
    group = {k: q[k] for k in roster.FOCUS}
    tables["policy"] = vocabulary(q, f)
    tables["second_policy"] = (
        pd.DataFrame(SIDE, columns="extra lead other trail lift wait".split())
        .rename_axis("id")
        .reset_index()
    )
    out = Study(a, f, early, q, group, anchors, tables)
    if not skip_witness:
        print(
            "物理截断所有训练段并比对每个参数的回放。",
            round(monotonic() - t0, 1),
            flush=True,
        )
        out.tables["training"] = witness.verify(a, f)
    return out


def second_half(job):
    a, f, early, q, group = job.a, job.f, job.earlier, job.orders, job.focus
    start = monotonic()

    def note(text):
        print(round(monotonic() - start, 1), text, flush=True)

    note("比对历史与分年度账户。")
    job.include(metrics.reports(a, early, q))
    note("逐笔、分钟、独立日账与故障重放。")
    job.include(execution.evidence(a, group))
    job.include(counterfactual.opportunities(a, q, job.tables))
    job.include(counterfactual.heads(a, group, job.tables["trades"]))
    job.include(counterfactual.failures(a, group))
    note("等风险、历史预算、剔除新股和阈值变动。")
    job.include(risk.study(a.tape, group))
    job.include(
        dict(high=risk.anchors(a.tape, group, f), variants=risk.changes(a.tape, group))
    )
    note("双账户资金隔离、同夜冲突和成交漏单。")
    job.include(blend.duo(a, q))
    job.include(paired.run(a.tape, q, job.tables))
    job.include(robust.cuts(a, q))
    job.include(robust.failures(a, q))
    note("按日截断、特征与独立逐仓抽查。")
    job.include(timing.features(a, f))
    job.include(
        dict(random=timing.audit_sample(a, f), prefixes=timing.prefixes(a, group))
    )
    note("多次选参诊断。")
    dual = robust.daily(job.tables["duo_ledger"])
    job.include(inference.exercise(a, f, q, job.anchors, dual=dual))
    job.include(dict(bootstrap=inference.bootstrap(a, group, dual=dual)))
    return job
