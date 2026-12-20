"""只读复核所有分表、试验约定、年度累计、合单、T+1、收盘现金和四日调拨。"""

from __future__ import annotations

import json
import re
from hashlib import sha256
from zipfile import ZipFile

import numpy as np
import pandas as pd

from . import annual, evidence, suite
from . import basis as b
from .__main__ import STEPS

PIN = "f025aa61046d3db031c26d415c916d409969aab2abf7e9b737d5068eb6f9baf7"
CONTRACT = "fdc22d63a9c971ff212afaf16c4f18dfb7ac1d839384f84af6d37e8de7c5d4a2"
PLANS = "ATTRIBUTION DEFENSE_PLAN EARLY_EXIT EXIT_PLAN EXPANSION FINAL_PLAN FREQUENCY_PLAN GUARD_PLAN INFERENCE_PLAN OUTAGE_PLAN PLAN ROTATION_PLAN SEPARATION SEQUENCE_PLAN SIZING_PLAN".split()
INDEX = ("README", "ANNUAL", "RISK", "METHOD", "EVIDENCE", "REPRODUCE")
N = 887


def close(x, y):
    np.testing.assert_allclose(x, y, rtol=1.0e-9, atol=2.0e-9)


def directory():
    docs = [(b.HERE / (k + ".md")).read_bytes().replace(b"\r\n", b"\n") for k in PLANS]
    assert sha256(b"".join(docs)).hexdigest() == CONTRACT
    totals = []
    n = r = 0
    for step in STEPS:
        here = b.HERE / step
        items = json.loads((here / "manifest.json").read_bytes())
        totals.append((step, items))
        packed = {key for key, v in items.items() if v["place"] != "."}
        assert {x.name for x in here.iterdir()} == set(items) - packed | {
            "manifest.json"
        } | {"detail.zip"}
        with ZipFile(here / "detail.zip") as z:
            assert len(z.namelist()) == len(packed) and set(z.namelist()) == packed
        for k in items:
            frame = suite.table(k.removesuffix(".csv"), step)
            n += 1
            r += len(frame)
    assert sha256(json.dumps(totals, sort_keys=True).encode()).hexdigest() == PIN
    assert n == 143 and r == 563126
    print(
        f"试验约定 {len(PLANS)} 份，{len(STEPS)} 组共 {n} 表 {r} 行，摘要和封包一致。"
    )


def crosscheck(frame):
    by = ["tag", "origin", "mode"]
    rows = frame[frame.year > 0].sort_values(by + ["year"])
    total = frame[frame.year == 0].set_index(by).sort_index()
    agg = rows.groupby(by)
    np.testing.assert_array_equal(
        agg[["n", "w", "days", "bought"]].sum(), total[["n", "w", "days", "bought"]]
    )
    growth = (1 + rows.gain).groupby([rows[k] for k in by]).cumprod()
    close(growth - 1, rows.cumulative)
    close(total.gain, agg.cumulative.last())
    close(total.gain, total.cumulative)
    assert (agg.dd.max() <= total.dd + 1.0e-9).all()
    close(frame.win, frame.w / frame.n.replace(0, np.nan))
    assert not frame.duplicated(by + ["year"]).any()
    assert set(frame.tag) == set(annual.NAMES)
    assert suite.table("grid_truncate", "accounts").difference.abs().max() == 0
    for step, k in (
        ("accounts", "prefix"),
        ("rotation", "rot_prefix"),
        ("accounts", "validation"),
        ("accounts", "grid_ledger"),
    ):
        assert suite.table(k, step).max_diff.abs().max() < 1.0e-8
    for step, k in (("accounts", "comparison"), ("rotation", "rot_checks")):
        assert suite.table(k, step).error.abs().max() < 1.0e-9
    print(f"按年复利、胜负与回撤核对 {len(total)} 个起点和情景组合。")


def cash(g):
    v = g.nav.to_numpy()
    y = np.r_[1.0, v[:-1]]
    c = g.cash.to_numpy()
    before = np.r_[1.0, c[:-1]]
    close(c, before - g.used + g.release)
    assert np.min(c) >= -1.0e-9 and np.max(g.used - before) <= 1.0e-9
    assert np.max(g.used - np.r_[0.0, (g.reserved * g.nav).to_numpy()[:-1]]) <= 1.0e-9
    assert (g.sold <= g.held.shift(fill_value=0.0)).all()
    close(g.held, (g.bought - g.sold).cumsum())
    close(1 - c / v, g.gross)
    close(g.dd, 1 - v / np.maximum.accumulate(np.r_[1.0, v])[1:])
    return v / y - 1


def linked(prefix):
    return pd.concat(
        [
            suite.table(k + prefix, d)
            for d, k in (("accounts", ""), ("defensive", "high_"), ("rotation", "rot_"))
        ],
        ignore_index=True,
    )


def ledger(frame):
    daily = linked("ledger")
    deals = linked("deals")
    view = annual.lookup(frame)
    for k in annual.BASE:
        g = daily[daily.tag == k].set_index("day")
        assert len(g) == N and g.index.is_unique and g.index.is_monotonic_increasing
        assert g.index[0] == b.G and g.index[-1] == 20261204
        r = cash(g)
        x = view.loc[k, 0]
        close(
            [
                g.nav.iloc[-1] - 1,
                g.dd.max(),
                g.gross.mean(),
                (g.held > 1).sum(),
                r.mean() * np.sqrt(242) / r.std(ddof=1),
            ],
            [x.gain, x.dd, x.mean_gross, x.multi, x.sharpe],
        )
        v = deals[deals.tag == k]
        assert (v.signal < v.buy).all() and v.buy.is_unique
        assert not v.extra.any() or k == "Original"
        close(v.log.sum(), np.log(g.nav.iloc[-1]))
        done = v[v.sell > 0]
        assert (done.buy < done.first_exit).all() and (
            done.first_exit <= done.sell
        ).all()
        close(done["return"], done.pnl / done.cost)
        assert len(done) == x.n and int((done["return"] > 1.0e-11).sum()) == x.w
        for year, z in g.groupby(g.index // 10000):
            tx = done[done.sell // 10000 == year]
            y = view.loc[k, year]
            prev = g.nav.shift(fill_value=1.0).loc[z.index[0]]
            path = np.r_[prev, z.nav.to_numpy()]
            close(
                [
                    len(tx),
                    (tx["return"] > 1.0e-11).sum(),
                    path[-1] / prev - 1,
                    (1 - path / np.maximum.accumulate(path)).max(),
                    path[-1] - 1,
                ],
                [y.n, y.w, y.gain, y.dd, y.cumulative],
            )
    print(f"主表 {len(annual.BASE)} 个账户按逐日现金、逐笔合并和年度平仓独立复算。")


def timing(frame):
    day = suite.table("final_signals", "challenge").set_index("day")
    count = (day.old | day.mature).rolling(4, min_periods=1).sum().shift(fill_value=0)
    close(day.all4, count)
    path = suite.table("final_book", "challenge")
    orders = suite.table("final_orders", "challenge")
    lots = suite.table("final_parts", "challenge")
    for (k, m), u in path.groupby(["tag", "mode"]):
        g = u.set_index("day")
        cash(g)
        assert len(g) == N and g.held.max() <= 2
        assert (g.added == 0).all()
        q = annual.lookup(frame, b.G, m).loc[k, 0]
        close(
            [g.nav.iloc[-1] - 1, g.dd.max(), g.sold.sum(), g.won.sum()],
            [q.gain, q.dd, q.n, q.w],
        )
        close(g.left_value + g.right_value, g.nav)
        close(g.left_cash + g.right_cash, g.cash)
        use = np.where(count.loc[g.index] > 0, 0.25, 0.75)
        close(g.target, use if k == annual.FIXED[0] else 1.0 - use)
        reset = ((g.held == 0) & (g.orders > 0)).shift(fill_value=False)
        close(g.reset, reset.astype(int))
        for key in ("left_units", "right_units"):
            assert g[key].diff().fillna(0)[~reset].abs().max() < 1.0e-9
        for arm in (0, 1):
            tx = lots[(lots.tag == k) & (lots["mode"] == m) & (lots.arm == arm)]
            assert not tx["add"].any() and tx.buy.is_unique
            assert (tx.buy[1:].to_numpy() > tx.sell[:-1].to_numpy()).all()
            dates = g.index.to_numpy()
            np.testing.assert_array_equal(
                dates[dates.searchsorted(tx.signal) + 1], tx.buy
            )
            assert (tx.trigger >= tx.buy).all() and (tx.sell > tx.trigger).all()
            assert (tx.due <= tx.sell).all()
            close(tx.actual, tx.money * tx.stock)
            t = orders[
                (orders.tag == k)
                & (orders["mode"] == m)
                & (orders.arm == arm)
                & (orders.px > 0)
            ]
            assert ((t.px <= t.high) & (t.px >= t.low)).all()
            for side in (0, 1):
                v = t[t.side == side]
                assert len(v) == len(tx)
                if side:
                    assert (
                        (v.high > v.quote).all()
                        and (v.px >= v.quote).all()
                        and (v.age >= 2).all()
                    )
                else:
                    assert (
                        (v.low < v.quote).all()
                        and (v.px <= v.quote).all()
                        and (v.age == 1).all()
                    )
            if m == "joint":
                assert ((t.direct) | (t.depth >= 5)).all()
    print(
        f"候选的 {len(path)} 个账户日、{len(orders)} 条申报、{len(lots)} 份成交与四日资金指令一致。"
    )


def variation(frame):
    cycles = suite.table("cycles", "attribution")
    actual = suite.table("cycle_rates", "attribution")
    for keys, g in cycles.groupby(["tag", "origin", "mode"]):
        k, origin, mode = keys
        assert (g.signal < g["first"]).all() and np.all(
            g["last"].to_numpy()[:-1] == g.signal.to_numpy()[1:]
        )
        v = actual[
            (actual.tag == k)
            & (actual.origin == origin)
            & (actual["mode"] == mode)
            & (actual.year == 0)
        ].set_index("policy")
        for method, share in (
            ("switch", g.target),
            ("low", 0.25),
            ("equal", 0.5),
            ("high", 0.75),
            ("after_mean", g.target.mean()),
        ):
            close(
                (1 + share * g.left + (1 - share) * g.right).prod() - 1,
                v.loc[method, "gain"],
            )
        if origin == b.G:
            close(
                v.loc["switch", "gain"],
                annual.lookup(frame, origin, mode).loc[k, 0].gain,
            )
    details = suite.table("seq_path", "sequence")
    summary = suite.table("seq_summary", "sequence")
    keys = "tag mode kind criterion first first_side second second_side".split()
    close(
        details.groupby(keys).log.sum().sort_index(),
        np.log1p(summary.set_index(keys).gain.sort_index()),
    )
    for row in summary[summary.kind == "case"].itertuples():
        part = details[
            (details.kind == "case")
            & (details.tag == row.tag)
            & (details["first"] == row.first)
            & (details.second == row.second)
        ]
        assert not part.buy.isin([row.first, row.second]).any()
    print("分期调拨、固定端点、漏单重放和对数归因核对通过。")


def overview(frame):
    """把结论表按显示精度逐格对回同起点年表，防止摘要和详细表分叉。"""
    from .annual import lookup

    text = (b.HERE / "README.md").read_text("utf8")
    source = lookup(frame)
    names = {v: k for k, v in annual.NAMES.items()}
    names["原均衡含补充仓"] = "Original"
    checked = set()
    for line in text.splitlines():
        if not line.startswith("| "):
            continue
        fields = [v.strip().replace("**", "") for v in line.strip("|").split("|")]
        if fields[0] == "账户":
            continue
        k = names[fields[0]]
        row = source.loc[k, 0]
        assert fields[1:] == [
            f"{row.w:.0f}/{row.n:.0f}",
            f"{row.win:.2%}",
            f"{row.gain:+.2%}",
            f"{row.dd:.2%}",
            f"{row.sharpe:.3f}",
            f"{row.multi:.0f}",
        ], k
        assert k not in checked
        checked.add(k)
    assert len(checked) == 10 and set(annual.FIXED) <= checked


def verify():
    directory()
    frame = annual.gather()
    crosscheck(frame)
    ledger(frame)
    timing(frame)
    variation(frame)
    overview(frame)
    assert annual.render(frame) == (b.HERE / "ANNUAL.md").read_text("utf8")
    assert evidence.render(frame) == (b.HERE / "RISK.md").read_text("utf8")
    for tag in [*INDEX, *PLANS]:
        for dest in re.findall(
            r"\]\(([^)]+)\)", (b.HERE / (tag + ".md")).read_text("utf8")
        ):
            if not dest.startswith(("https://", "#")):
                assert (b.HERE / dest.split("#")[0]).exists(), (tag, dest)
    print("年表文本及本地报告链接核对通过。本检查不校验封存前的真实数据完整性。")
