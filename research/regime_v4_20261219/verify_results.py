"""不加载行情缓存的快速验算。只读本研究结果，检查年度合并、逐笔资金与日回撤。"""

from __future__ import annotations

from pathlib import Path
import json
import hashlib
import numpy as np
import pandas as pd


HERE = Path(__file__).resolve().parent
OUT = HERE / "results"


def table(name):
    return pd.read_csv(OUT / f"{name}.csv")


def annual():
    source = table("actions")
    summary = source.set_index(["origin", "mode", "code"])
    parts = table("actions_yearly")
    assert len(summary) == 72 and summary.index.is_unique
    assert source["n"].gt(0).all()
    np.testing.assert_allclose(source.win, source.w / source.n, rtol=0, atol=1e-10)
    groups = parts.groupby(["origin", "mode", "code"])
    assert len(summary) == groups.ngroups
    for key, part in groups:
        total = summary.loc[key]
        assert part.year.is_unique and part.year.is_monotonic_increasing
        assert part.n.sum() == total.n and part.w.sum() == total.w
        assert part.days.sum() == total.days
        assert abs((1 + part.gain).prod() - 1 - total.gain) < 1e-8
        assert part.dd.max() <= total.dd + 1e-10
    return summary


def ledgers(summary):
    daily = table("path")
    assert daily.day.is_unique and daily.day.is_monotonic_increasing
    for code in ("V4", "L50H"):
        for mode in ("matched", "direct_only"):
            key = f"{code}_{mode}_"
            nr = daily[key + "nav"]
            drawdown = 1 - nr / np.maximum(1, nr.cummax())
            np.testing.assert_allclose(
                drawdown, daily[key + "drawdown"], atol=1e-9, rtol=0
            )
            d = summary.loc[20200101, mode, code]
            assert (
                abs(drawdown.max() - d.dd) < 1e-9
                and abs(nr.iloc[-1] - 1 - d.gain) < 1e-9
            )
            assert daily[key + "sold"].sum() == d.n
    total = 0
    for name in ("fills", "actions_fills"):
        t = table(name)
        assert (
            (t.signal < t.buy).all()
            and (t.buy <= t.exit_trigger).all()
            and (t.exit_trigger < t.sell).all()
        )
        assert (t.entry <= t.bid + 1e-10).all() and (t.sold_at + 1e-10 >= t.ask).all()
        assert (t.invested <= t.reserved + 1e-10).all() and (t.reserved <= 0.5).all()
        for (code, mode), g in t.groupby(["code", "mode"]):
            path = g.sort_values("buy")
            assert path.buy.is_unique and path.sell.is_unique
            assert (path.sell.to_numpy()[:-1] < path.buy.to_numpy()[1:]).all()
            assert (path.sell.to_numpy()[:-1] <= path.signal.to_numpy()[1:]).all()
            np.testing.assert_allclose(
                (1 + path.account_change).cumprod(), path.exit_nav, rtol=0, atol=1e-8
            )
            np.testing.assert_allclose(
                path.invested * path.stock_return,
                path.account_change,
                rtol=0,
                atol=1e-9,
            )
            total += len(path)
            if (20200101, mode, code) in summary.index:
                d = summary.loc[20200101, mode, code]
                assert len(path) == d.n and (path.stock_return > 1e-11).sum() == d.w
                assert abs(path.exit_nav.iloc[-1] - 1 - d.gain) < 1e-8
    return total


def effects(summary):
    v4 = summary.loc[20200101, "matched", "V4"]
    alt = summary.loc[20200101, "matched", "L50H"]
    assert (
        abs(
            table("trades_changed").logedge.sum()
            - np.log((1 + alt.gain) / (1 + v4.gain))
        )
        < 1e-9
    )
    m = table("miss_detail")
    assert len(m) == 32 and m["mask"].is_unique
    assert m.loc[m.missed.gt(0), "diff_gain"].lt(0).all()
    assert m.loc[m.missed.eq(0), "diff_gain"].gt(0).all()
    for name in ("shadow_check", "timing"):
        assert table(name).mismatch.eq(0).all()
    assert table("reconciliation").maxdiff.max() < 1e-10


def main():
    if not __debug__:
        raise RuntimeError("请启用断言")
    locked = (OUT / "locked.json").read_text("utf8")
    assert (
        hashlib.sha256(locked.encode()).hexdigest()
        == (OUT / "locked.sha256").read_text("utf8").strip()
    )
    assert json.loads(locked)["fingerprint"] == "bf664a9aff884408"
    summary = annual()
    count = ledgers(summary)
    effects(summary)
    print(f"{len(summary)} 组年度合并、{count} 条模拟成交、主路径回撤和归因检查通过。")


if __name__ == "__main__":
    main()
