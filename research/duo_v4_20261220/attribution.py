"""冻结的两套候选风险归因。比较 5/6/7 日、漏掉关键月份及单次变更一天的后果。"""

from __future__ import annotations

from dataclasses import replace
from hashlib import sha256

import numpy as np
import pandas as pd

from . import allocation as al
from . import allocation_check as ac
from . import basis as b
from . import catalog as cat
from . import challenge, cycles, failures, rotation_report, suite
from . import rotation as rt

PIN = "37026e41a2fa88ea0bb680c38985faf1b1c03a7d187cbc66e171a127e3d69961"


def change(opts, series, life, day=0):
    key = series[0][0]
    assert "H_" in key
    p = opts[key]

    def copy(r):
        assert r.life_l == 6
        modified = r._replace(life_l=life)
        # 日期加一只用作单日闭区间右界的次日键，即使不在交易日历中也不影响选择。
        return {0: r, day: modified, day + 1: r} if day else modified

    return opts | {key: replace(p, left=copy(p.left), right=copy(p.right))}


def compare(paths):
    """已平仓批次按同一买日和证券配对。逐日组合的对数收益严格加和。"""
    out = []
    for age in (5, 7):
        labels = ["symbol", "name", "buy"]
        z = paths[6].merge(
            paths[age],
            on=labels,
            how="outer",
            validate="1:1",
            indicator=True,
            suffixes=("_center", "_other"),
        )
        z["group"] = z.pop("_merge").astype(str)
        z["diff"] = z.log_center.fillna(0) - z.log_other.fillna(0)
        np.testing.assert_allclose(
            z["diff"].sum(), paths[6].log.sum() - paths[age].log.sum(), atol=1.0e-10
        )
        out.append(z.assign(other=age))
    return pd.concat(out, ignore_index=True)


def calendars(t, periods, diff):
    # 全部压测仅拒绝对应早晨的买单，绝不删除当日行情、已有持仓和卖单。
    ix = failures.calendar(t)
    buy = t.day[ix]
    trials = [
        ("base", []),
        ("YAT", [20241024]),
        ("JAHB", [20241015]),
        ("chain", [20241015, 20241024]),
    ]
    for y in (5, 7):
        trials.append(
            ("diff" + str(y), diff[diff.other == y].nlargest(2, "diff").buy.to_list())
        )
    first = periods.nlargest(1, "difference").iloc[0]
    trials.append(("period", buy[(buy >= first["first"]) & (buy <= first["last"])]))
    for m in np.unique(t.day[t.day >= b.G] // 100):
        trials.append((str(m), buy[buy // 100 == m]))
    events = np.zeros((len(trials), len(t.day), 2), np.int8)
    desc = []
    for j, (kind, days) in enumerate(trials):
        ids = t.day.searchsorted(days)
        np.testing.assert_array_equal(t.day[ids], days)
        events[j, ids, 0] = -1
        desc.append(dict(omit=kind, signals=len(days), dates=" ".join(map(str, days))))
    return desc, events


def single(a, f, opts, tag, series, mode, book):
    """对每个原领涨计划进行一次前后偏移，触发后的后续单均使用原规则。"""
    t = a.tape
    lo = t.day.searchsorted(b.G)
    test_ids = np.flatnonzero((book.orders.to_numpy() > 0) & (t.leg[lo:] == 0))
    rows = []
    for i in test_ids:
        d = int(book.index[i])
        assert t.code[lo + i] >= 0
        for life in (5, 7):
            pool = change(opts, series, life, d)
            g, v, _ = rt.view(a, f, pool, series, b.G, mode)
            np.testing.assert_allclose(
                g.iloc[: min(i + 2, len(g))],
                book.iloc[: min(i + 2, len(g))],
                atol=1.0e-10,
            )
            where = np.flatnonzero((g.bought != book.bought).to_numpy())
            idx = np.flatnonzero(np.abs((g.nav - book.nav).to_numpy()) > 1.0e-10)
            orig = book.bought.to_numpy()

            def trade(at):
                return " ".join(
                    str(book.index[j]) + "@" + a.names[t.code[lo + j - 1]] for j in at
                )

            rows.append(
                dict(
                    tag=tag,
                    mode=mode,
                    signal=d,
                    symbol=a.names[t.code[lo + i]],
                    touched=int(i + 1 < len(g) and orig[i + 1]),
                    life=life,
                    first_change=g.index[idx[0]] if len(idx) else 0,
                    changes=len(where),
                    lost=trade(where[orig[where] > 0]),
                    new=trade(where[orig[where] == 0]),
                    gap=v[0] - (book.nav.iloc[-1] - 1),
                    **al.result(v),
                )
            )
    # 用 Python 另行核对分支切换是否只绑定一次。买入时保留的规则不随次日参数变更。
    for row in (min(rows, key=lambda x: x["gap"]), max(rows, key=lambda x: x["gap"])):
        parameters = change(opts, series, row["life"], row["signal"])
        g, _, data = ac.proof(a, f, parameters, series, b.G, mode)
        np.testing.assert_allclose(g.nav.iloc[-1] - 1, row["gain"], atol=1.0e-10)
        z = data["parts"].query("leg == 0")
        np.testing.assert_array_equal(
            z.life, np.where(z.signal == row["signal"], row["life"], 6)
        )
    return rows


def run(a, f, q, opts):
    assert (
        sha256(
            (b.HERE / "ATTRIBUTION.md").read_bytes().replace(b"\r\n", b"\n")
        ).hexdigest()
        == PIN
    )
    q, opts = cat.extend(q, opts, f)
    a, opts = rotation_report.load(a, f, q, opts)
    methods, ff = rotation_report.define(
        {k: suite.table(k, "rotation") for k in ("rot_choices", "freq_picks")}, a, f
    )
    locked = {k: methods[k] for k in challenge.LOCKED}
    data = cycles.study(a, ff, opts, locked)
    records = []
    trades = []
    joint = []
    examples = []
    matched = suite.table("final_neighbors", "challenge")
    periods = data["cycles"]
    for tag, series in locked.items():
        for mode in ("matched", "direct", "joint", "late", "five"):
            paths = {}
            for life in (5, 6, 7):
                pool = change(opts, series, life)
                book, _, d = ac.proof(a, ff, pool, series, b.G, mode)
                check = matched[
                    (matched["mode"] == mode)
                    & (matched.tag == tag)
                    & (matched.origin == b.G)
                    & (matched.arm == "both")
                    & (matched.field == ("center" if life == 6 else "life_l"))
                    & (matched["shift"] == life - 6)
                ]
                assert len(check) == 1
                np.testing.assert_allclose(
                    book.nav.iloc[-1] - 1, check.gain.iloc[0], atol=1.0e-10
                )
                paths[life] = d["deals"]
                trades.append(paths[life].assign(tag=tag, mode=mode, life=life))
                if life == 6 and mode in ("matched", "joint", "late"):
                    examples.extend(single(a, ff, opts, tag, series, mode, book))
            delta = compare(paths)
            joint.append(delta.assign(tag=tag, mode=mode))
            p = periods[
                (periods.origin == b.G)
                & (periods["mode"] == mode)
                & (periods.tag == tag)
            ]
            meta, events = calendars(a.tape, p, delta)
            for life in (5, 6, 7):
                pool = change(opts, series, life)
                z = ac.scenario(a, ff, pool, series, events, mode)
                np.testing.assert_allclose(
                    np.log1p(z[0, 0]), paths[life].log.sum(), atol=1.0e-10
                )
                for j, entry in enumerate(meta):
                    records.append(
                        dict(
                            tag=tag,
                            mode=mode,
                            life=life,
                            **entry,
                            **dict(zip(failures.FIELDS, z[j], strict=True)),
                        )
                    )
            # 同时拒买同一批次，原均衡、各半和 W 都从空仓重放。
            for ref in ("Original", "W", series[0][0]):
                z = failures.scenario(a, q, opts, ref, events, mode)
                for j, entry in enumerate(meta):
                    records.append(
                        dict(
                            tag=tag + "_" + ref,
                            mode=mode,
                            life=0,
                            **entry,
                            **dict(zip(failures.FIELDS, z[j], strict=True)),
                        )
                    )
        print("期限与资金核对", tag, flush=True)
    data.update(
        life_one=pd.DataFrame(examples),
        life_remove=pd.DataFrame(records),
        life_deals=pd.concat(trades, ignore_index=True),
        life_diff=pd.concat(joint, ignore_index=True),
    )
    return data, {"life_deals", "life_diff", "cycles"}
