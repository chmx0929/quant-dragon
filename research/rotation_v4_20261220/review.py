"""只读校验。本模块从已归档的行反推账户和年度结论，不运行行情生成或线上任务。"""

from __future__ import annotations

import json
import re
from hashlib import sha256
from math import comb
from urllib.parse import unquote, urlsplit

import numpy as np
import pandas as pd

from . import (
    fieldtables,
    finalists,
    gate_report,
    hold_report,
    inputs,
    intrareport,
    publication,
    storage,
    supplement,
)
from .__main__ import PHASES
from .inputs import ROOT
from .storage import get

SEAL = ROOT / "CHECKSUMS.json"
YEAR = (0, 2023, 2024, 2025, 2026)
TOL = 2e-9


def lf(path):
    return path.read_bytes().replace(b"\r\n", b"\n")


def hashes():
    """只锁源文件、说明、公开明细与每阶段清单。清单另锁定每个表的未压缩内容。"""
    files = [p for p in ROOT.iterdir() if p.suffix in (".py", ".md", ".csv")]
    files.extend(storage.SAVED.glob("*/manifest.json"))
    return {
        p.relative_to(ROOT).as_posix(): sha256(lf(p)).hexdigest() for p in sorted(files)
    }


def seal():
    # 仅供首次发行时调用，不接受删除或覆盖现有摘要。
    with SEAL.open("x", encoding="utf-8", newline="\n") as fh:
        json.dump(hashes(), fh, indent=2, ensure_ascii=False, sort_keys=True)
        fh.write("\n")


def same(a, b):
    np.testing.assert_allclose(a, b, rtol=1e-9, atol=TOL, equal_nan=False)


def accounts():
    """不依赖引擎的日收益计算，独立按买日、最终卖出日和跨年净值结转。"""
    annual = (
        intrareport.joined("annual").set_index(["source", "tag", "year"]).sort_index()
    )
    assert annual.index.is_unique and len(annual) == 270
    nav = intrareport.joined("nav")
    trades = intrareport.joined("deals")
    rotations = intrareport.joined("switches")
    assert not trades.duplicated(["source", "tag", "buy"]).any()
    assert not rotations.duplicated(["source", "tag", "day"]).any()
    first = nav[(nav.source == "main") & (nav.tag == "v4")].day
    dates = pd.Index(first)
    assert dates.is_unique and dates.is_monotonic_increasing and len(dates) == 887
    assert (dates[0], dates[-1]) == (inputs.FIRST, inputs.END)
    assert len(nav) == 54 * len(dates)
    assert (trades.sell > 0).all()  # 本区间最后一日恰好无在仓，不虚拟强平。
    assert (trades.buy < trades["first"]).all() and (
        trades["first"] <= trades.sell
    ).all()
    assert (trades.sell > trades.buy).all() and (trades.cost > 0).all()
    assert dates.get_indexer(trades.signal).min() >= 0
    np.testing.assert_array_equal(
        dates.get_indexer(trades.buy), dates.get_indexer(trades.signal) + 1
    )
    np.testing.assert_array_equal(
        dates.get_indexer(trades.sell) - dates.get_indexer(trades.signal), trades.age
    )
    np.testing.assert_array_equal(trades.win, trades.ret.gt(1e-11).astype(int))
    same(trades.cost * trades.ret, trades.gain)
    same(trades.release - trades.cost, trades.gain)
    for (source, k), frame in nav.groupby(["source", "tag"]):
        g = frame.set_index("day")
        assert g.index.equals(dates)
        d = trades[(trades.source == source) & (trades.tag == k)]
        s = rotations[(rotations.source == source) & (rotations.tag == k)]
        assert g.cash.min() >= -TOL and g.nav.min() > 0 and g.locked.min() >= -TOL
        assert (g.used <= g.locked.shift(fill_value=0) + TOL).all()
        assert (g.locked <= g.cash + TOL).all() and (
            g.gross + g.reserved <= 1 + TOL
        ).all()
        same(g.nav * (1 - g.gross), g.cash)
        same(1 + (g.release - g.used).cumsum(), g.cash)
        same(g.dd, 1 - g.nav / g.nav.cummax().clip(lower=1))
        same(g.held, (g.bought - g.sold).cumsum())
        assert (g.held >= 0).all() and g.held.iloc[-1] == 0
        same(g.used, d.groupby("buy").cost.sum().reindex(dates, fill_value=0))
        same(g.release.sum(), d.release.sum())
        same(g.sold, d.groupby("sell").size().reindex(dates, fill_value=0))
        same(g.won, d.groupby("sell").win.sum().reindex(dates, fill_value=0))
        same(np.log(g.nav.iloc[-1]), d.growth.sum())
        same(g.nav.iloc[-1] - 1, d.gain.sum())
        same(g.swap_buys, s.groupby("day").size().reindex(dates, fill_value=0))
        if len(s):
            assert (s.freeze <= s.money + TOL).all() and (
                s.weight <= s.freeze + TOL
            ).all()
            assert (s.price > 0).all() and (s.price <= s["quote"]).all()
            assert (s.old_symbol != s.new_symbol).all() and (s.old_filled > 0).all()
            assert (s.signal < s.day).all() and (s.held < s.signal).all()
            seq = d.set_index("signal")
            np.testing.assert_array_equal(seq.loc[s.signal, "symbol"], s.new_symbol)
            np.testing.assert_array_equal(seq.loc[s.held, "symbol"], s.old_symbol)
            same(
                seq.loc[s.signal, "swap_amount"].to_numpy(),
                s.weight.to_numpy() * g.loc[s.signal, "nav"].to_numpy(),
            )
        prev = g.nav.shift(fill_value=1.0)
        for y in YEAR:
            a = annual.loc[(source, k, y)]
            part = g if y == 0 else g[g.index // 10000 == y]
            done = d if y == 0 else d[d.sell // 10000 == y]
            assert (a["first"], a["last"], a.days) == (
                part.index[0],
                part.index[-1],
                len(part),
            )
            assert (a.w, a.n) == (done.win.sum(), len(done))
            path = np.r_[prev.loc[part.index[0]], part.nav.to_numpy()]
            r = np.diff(path) / path[:-1]
            same(a.win, done.win.mean())
            same(a.gain, path[-1] / path[0] - 1)
            same(a.cumulative, path[-1] - 1)
            same(a.dd, np.max(1 - path / np.maximum.accumulate(path)))
            same(a.sharpe, np.mean(r) * np.sqrt(242) / r.std(ddof=1))
            same(a.vol, r.std(ddof=1) * np.sqrt(242))
            same(a.mean_gross, part.gross.mean())
            same(a.worst, r.min())
        same(np.prod(1 + annual.loc[(source, k), :].drop(index=0).gain), g.nav.iloc[-1])
    return dates, len(trades), len(rotations)


def tickets(dates):
    """检查两个估价下有原始订单记录的 25 组，包括卖出总份额和申报时点。"""
    second = get("auctionproof", "orders")
    count = 0
    more = get("cycles", "orders")
    for source, o in (
        ("main", publication.chosen("orders")),
        ("strict", second[second["mode"] == "direct"]),
    ):
        o = pd.concat([o, more[more.source == source]], ignore_index=True)
        assert set(o.tag) == set(publication.LABELS) | set(intrareport.EXTRA)
        assert o.action.isin(["buy", "sell"]).all() and o.px.ge(0).all()
        assert (o.decided < o.day).all() and (o.due <= o.day).all()
        assert (
            dates.get_indexer(o.day).min() >= 0
            and dates.get_indexer(o.signal).min() >= 0
        )
        np.testing.assert_array_equal(
            dates.get_indexer(o.day) - dates.get_indexer(o.signal), o.age
        )
        assert (o.loc[o.action == "buy", "age"] == 1).all()
        assert (o.loc[o.action == "sell", "age"] >= 2).all()
        ok = o[o.px > 0]
        assert (ok.executable.eq(1) & ok.allowed.eq(1)).all()
        assert (ok.floor <= ok["quote"]).all() and (ok["quote"] < ok.upper).all()
        assert (ok.low <= ok.px).all() and (ok.px <= ok.high).all()
        if source == "strict":
            assert (ok.opening == ok.direct).all()
            assert (ok.loc[ok.opening, "day"] >= inputs.DIRECT).all()
        b = ok[ok.action == "buy"]
        s = ok[ok.action == "sell"]
        assert (
            (b.st == 0).all()
            and (b.low < b["quote"]).all()
            and (b.px <= b["quote"]).all()
        )
        assert (s.high > s["quote"]).all() and (s.px >= s["quote"]).all()
        key = ["tag", "wallet", "signal", "symbol"]
        assert not b.duplicated(key).any()
        by_sale = s.groupby(key)
        assert by_sale.size().index.equals(b.set_index(key).sort_index().index)
        same(by_sale.ratio.sum(), 1)
        deals = intrareport.joined("deals")
        d = (
            deals[(deals.source == source) & deals.tag.isin(o.tag.unique())]
            .set_index(["tag", "signal", "symbol"])
            .sort_index()
        )
        by_entry = b.groupby(["tag", "signal", "symbol"])
        by_exit = s.groupby(["tag", "signal", "symbol"])
        assert by_entry.size().index.equals(d.index) and by_exit.size().index.equals(
            d.index
        )
        same(d.pieces, by_entry.size())
        same(d.n_sales, by_exit.size())
        same(d["first"], by_exit.day.min())
        same(d.sell, by_exit.day.max())
        count += len(o)
    return count


def controls():
    w = get("reference", "witness")
    assert set(w.tag) == set(publication.CORE[:6])
    assert (w.days == 887).all() and (w.windows == 5).all()
    assert w[["max_nav", "max_trade", "max_year"]].to_numpy().max() < 1e-8
    proof = get("boundary", "checks")
    assert len(proof) == 33 and proof.delta.max() < 1e-9
    x = get("capital", "totals").iloc[0]
    assert x.positions == 11485516 and x.strict_KK4 == 0
    p = get("tail", "pairs")
    for d in (1, 2, 3):
        z = p[(p.group == "all") & (p.days == d)]
        assert len(z) == comb(12, 2) and z.n.eq(comb(134, d)).all()
    assert get("tail", "sell").n.sum() == 1307213
    times = get("footprint", "orders")
    assert (times.compatible >= times.cross).all()
    assert ((times.gap == 0) == (times.bars == 0)).all()
    for k, base in (("L45", "L35"), ("L45_U", "L35_U")):
        # 两个只改变调拨权重的版本，逐单对照可见时点、价格、股票和触发原因。
        left = times[times.tag == k].drop(columns="tag").reset_index(drop=True)
        right = times[times.tag == base].drop(columns="tag").reset_index(drop=True)
        pd.testing.assert_frame_equal(left, right, check_exact=True)
    path = get("footprint", "summary")
    assert len(path) == 48 and path.missing.sum() == 0 and path.max_gross.max() <= 1
    assert (path.dd <= path.compatible + TOL).all() and (
        path.compatible <= path.adverse + TOL
    ).all()
    caps = get("overlap", "outcomes")
    assert (caps.left_max <= caps.cap / 100 + TOL).all() and caps.tied.max() <= 1 + TOL
    for section, table in (
        ("footprint", "checks"),
        ("overlap", "checks"),
        ("cycles", "proof"),
    ):
        assert get(section, table).delta.max() < 1e-9
    groups = get("cycles", "blocks")
    impact = get("cycles", "impact")
    vals = intrareport.joined("annual")
    for mode, expected in (("main", 46), ("strict", 47)):
        periods = groups[groups.source == mode]
        assert len(periods) == expected
        assert (periods["last"] >= periods["first"]).all()
        assert (periods["first"].to_numpy()[1:] > periods["last"].to_numpy()[:-1]).all()
        y = vals[(vals.source == mode) & (vals.year == 0)].set_index("tag")
        for k in (*finalists.KEYS, *intrareport.EXTRA):
            same(periods[k].sum(), np.log1p(y.loc[k, "gain"]))
        for depth in (1, 2, 3):
            temp = impact[(impact.source == mode) & (impact.depth == depth)]
            assert len(temp) == 52 and temp.n.eq(comb(expected, depth)).all()
            same(np.log1p(temp.worst_gain) - np.log1p(temp.worst_control), temp.worst)
    return int(x.positions)


def reports():
    total = set()
    for writer in (
        publication,
        supplement,
        fieldtables,
        finalists,
        intrareport,
        gate_report,
        hold_report,
    ):
        for file, body in writer.make().items():
            assert file not in total
            assert lf(ROOT / file) == body, file
            total.add(file)
    # 独立核对给读者的两张简表，防止文字编辑时数字或列顺序漂移。
    doc = lf(ROOT / "README.md").decode()
    ann = intrareport.joined("annual").set_index(["source", "tag", "year"])
    for mode in ("main", "strict"):
        for k in (*finalists.KEYS, *intrareport.EXTRA):
            if k == "L45":
                continue
            cols = []
            for year in (2023, 2024, 2025, 2026, 0):
                a = ann.loc[mode, k, year]
                cols.append(f"{a.win:.2%} / {a.gain:+.2%} / {a.dd:.2%}")
            cols.extend([f"{int(a.w)}/{int(a.n)}", f"{a.sharpe:.3f}"])
            assert "| " + " | ".join(cols) + " |" in doc, (mode, k)
    for f in ROOT.glob("*.md"):
        for link in re.findall(r"\]\(([^)\n]+)\)", f.read_text(encoding="utf-8")):
            url = urlsplit(link)
            if not url.scheme and url.path:
                assert (ROOT / unquote(url.path)).exists(), (f.name, link)
    return len(total)


def verify():
    inputs.check()
    locked = json.loads(SEAL.read_bytes())
    now = hashes()
    assert now == locked, sorted(
        k for k in set(now) | set(locked) if now.get(k) != locked.get(k)
    )
    assert set(PHASES) == {p.name for p in storage.SAVED.iterdir()}
    sizes = [storage.verify(k) for k in PHASES]
    tables, rows = map(sum, zip(*sizes, strict=True))
    print(
        f"归档核对 {len(PHASES)} 阶段，{tables} 表，{rows:,} 行。已核对 {len(locked)} 项摘要。"
    )
    dates, trades, swaps = accounts()
    orders = tickets(dates)
    positions = controls()
    n = reports()
    print(
        f"资金与净值 {len(dates)} 日 × 27 方案 × 2 估价，{trades:,} 笔，{swaps} 条换入。另核对 25 组委托 {orders:,} 张。"
    )
    print(f"参数位置 {positions:,}，复核 {n} 份派生文件和文内本地引用。")
