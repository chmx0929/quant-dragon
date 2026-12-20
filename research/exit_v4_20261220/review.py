"""轻量复查全部归档和各类报告。不接触真实计划。逐笔与年度检查独立于网格选优。"""

from __future__ import annotations

import json
import re
from hashlib import sha256
from zipfile import ZipFile

import numpy as np

from . import (
    allocation,
    comparison,
    evidencetables,
    jointtables,
    materials,
    risktables,
    searchtables,
    sourcetables,
    suite,
)
from . import (
    design as d,
)
from . import (
    finalbook as ext,
)
from . import (
    publication as pub,
)
from .__main__ import STEPS

ROOT = d.HERE
PLANS = {
    "PLAN": "design",
    "GRID_PLAN": "grid",
    "EXPAND_PLAN": "offers",
    "CLOCK_PLAN": "clocks",
    "SIMPLE_PLAN": "simple",
    "SIMPLE_SCORE": "simple",
    "FAST_PLAN": "sprint",
    "BRIDGE_PLAN": "bridge",
    "CHECK_PLAN": "readouts",
    "DIAGNOSIS_PLAN": "diagnosis",
    "BALANCE_PLAN": "balance",
    "SPREAD_PLAN": "spread",
    "PARTIAL_PLAN": "partial",
    "INFERENCE_PLAN": "family",
    "FRONTIER_PLAN": "frontier",
    "ROUTE_PLAN": "route",
    "SLEEVES_PLAN": "sleeves",
    "FUNDS_PLAN": "funds",
    "WEIGHT_PLAN": "weights",
    "SOURCE_PLAN": "local",
    "JOINT_PLAN": "joint",
    "ROLL_PLAN": "roll",
    "CONTROL_PLAN": "control",
}


def plans():
    for name, mod in PLANS.items():
        field = "SCORE" if name == "SIMPLE_SCORE" else "PIN"
        code = (ROOT / (mod + ".py")).read_text("utf-8")
        pin = re.findall("^" + field + r' = "([a-f0-9]{64})"', code, re.M)
        assert len(pin) == 1, (name, pin)
        d.verify(name + ".md", pin[0])


def manifests():
    records = []
    for stage in STEPS:
        dest = ROOT / stage
        tables = json.loads((dest / "manifest.json").read_bytes())
        packed = set()
        expected = {"manifest.json"}
        size = 0
        for name, obj in tables.items():
            assert name.endswith(".csv") and obj["place"] in (".", "detail.zip")
            if obj["place"] == ".":
                expected.add(name)
            else:
                packed.add(name)
            body, n = suite.raw(name[:-4], stage)
            assert len(body.splitlines()) == n + 1, (name, n)
            size += n
        if packed or (dest / "detail.zip").is_file():
            expected.add("detail.zip")
            with ZipFile(dest / "detail.zip") as z:
                assert sorted(z.namelist()) == sorted(packed)
        assert {p.name for p in dest.iterdir()} == expected, stage
        records.append((stage, len(tables), size))
    return records


def ledger(annual):
    """按交易日、年初净值、日终现金及实卖日独立重算。只比较未四舍五入的值。"""
    v = ext.gather("nav").sort_values(["tag", "day"])
    z = v.groupby("tag", sort=True)
    assert len(z) == 940 and z.size().eq(887).all()
    assert not v.duplicated(["tag", "day"]).any()
    n = len(z)
    dates = v.day.to_numpy().reshape(n, -1)
    assert (dates == dates[0]).all() and (np.diff(dates[0]) > 0).all()
    assert dates[0, 0] == d.b.G and dates[0, -1] == 20261204

    def col(k):
        return v[k].to_numpy().reshape(n, -1)

    def prior(x, y):
        return np.column_stack([np.full(n, y), x[:, :-1]])

    def close(a, b):
        np.testing.assert_allclose(a, b, atol=2e-9, rtol=2e-9)

    nav, cash, held, spent, returned = [
        col(k) for k in ("nav", "cash", "held", "used", "release")
    ]
    assert (cash >= -1e-10).all() and (nav > 0).all()
    assert np.all(spent <= prior(cash, 1) + 1e-9)
    close(nav * (1 - col("gross")), cash)
    close(cash, prior(cash, 1) + returned - spent)
    close(np.cumsum(col("bought") - col("sold"), axis=1), held)
    assert (col("sold") <= prior(held, 0)).all() and (col("won") <= col("sold")).all()
    assert np.all(held >= 0) and np.all(
        held[np.array(z.size().index) != "Original"] <= 2
    )
    r = nav / prior(nav, 1) - 1
    marks = dates[0] // 10000
    for year in (0, 2023, 2024, 2025, 2026):
        idx = np.flatnonzero(marks == year) if year else np.arange(len(marks))
        first, last = idx[0], idx[-1]
        prev = nav[:, first - 1] if first else np.ones(n)
        basis = annual[annual.year == year].set_index("tag").loc[z.size().index]
        peak = np.maximum.accumulate(np.column_stack([prev, nav[:, idx]]), axis=1)[
            :, 1:
        ]
        draw = 1 - nav[:, idx] / peak
        if not year:
            close(draw, col("dd"))
        daily = r[:, idx]
        vol = daily.std(axis=1, ddof=1) * np.sqrt(242)
        wins, sold = col("won")[:, idx].sum(1), col("sold")[:, idx].sum(1)
        assert (sold > 0).all()
        for key, estimated in [
            ("w", wins),
            ("n", sold),
            ("win", wins / sold),
            ("gain", nav[:, last] / prev - 1),
            ("cumulative", nav[:, last] - 1),
            ("dd", draw.max(1)),
            ("vol", vol),
            ("sharpe", daily.mean(1) * 242 / vol),
            ("carry", held[:, last]),
        ]:
            close(estimated, basis[key].to_numpy())
        assert (basis["first"] == dates[0, first]).all() and (
            basis["last"] == dates[0, last]
        ).all()
    return v


def positions(v, deals, orders):
    a = ext.gather("marks")
    # 旧四套的 end_value 是当日卖出结算额，非卖后市值。先对回回款，再把卖清量当作 0 股。
    old_sale = a.tag.isin(d.OLD[:4]) & a.release.gt(0)
    assert a.loc[old_sale, "remaining"].eq(0).all()
    np.testing.assert_allclose(
        a.loc[old_sale, "value"], a.loc[old_sale, "release"], atol=1e-9
    )
    a.loc[old_sale, "value"] = 0.0
    assert (a.loc[a.remaining.abs() < 1e-10, "value"].abs() < 1e-9).all()
    account = v.set_index(["tag", "day"]).sort_index()
    start = account.groupby(level=0).nav.shift(fill_value=1)
    local = (
        a.groupby(["tag", "day"])[["change", "used", "release", "value", "growth"]]
        .sum()
        .reindex(account.index, fill_value=0)
    )

    def close(s, t):
        np.testing.assert_allclose(s, t, atol=2e-9, rtol=2e-9)

    close(local["change"], account.nav - start)
    close(local.used, account.used)
    close(local.release, account.release)
    close(local.growth, np.log(account.nav / start))
    close(local.value + account.cash, account.nav)
    u = a.groupby(["tag", "signal", "symbol"])[["used", "release", "growth"]].sum()
    calc = deals.set_index(u.index.names).reindex(u.index)
    close(u.release / u.used - 1, calc.ret)
    close(u.growth, calc.growth)
    close(calc.portion.groupby(level=0).sum(), 1)
    close((calc.ret > 1e-11).astype(int), calc.win)
    closed = deals.groupby(["tag", "sell"]).win.agg(["size", "sum"])
    closed.index.names = account.index.names
    close(closed.reindex(account.index, fill_value=0), account[["sold", "won"]])
    assert (orders.day > orders.signal).all()
    actual = orders[orders.px > 0]
    assert actual.px.between(actual.floor, actual.upper).all()
    sold = actual[actual.action == "sell"]
    assert (sold.high > sold.floor).all()
    for k in ("triple", "miss"):
        s = suite.table("summary", k)
        assert (s["size"] == 392084).all()
        assert suite.table("cross", k).error.max() < 1e-9
    assert suite.table("triple_summary", "jointcheck")["size"].eq(392084).all()
    assert suite.table("triple_cross", "jointcheck").error.max() < 1e-9
    return len(a)


def reports():
    annual = pub.years(ext)
    v = ledger(annual)
    files, checks, deals, orders = pub.transactions(
        tuple(ext.overview().index), ext, pub.AUDIT
    )
    total = positions(v, deals, orders)
    print(
        "核验",
        len(annual) // 5,
        "个标签",
        len(annual),
        "个年度或全段结果",
        len(orders),
        "条票据",
        len(deals),
        "笔",
        total,
        "条逐侧日记录",
        flush=True,
    )
    files.update(
        {
            "annual.csv": pub.annual_csv(annual),
            "ANNUAL.md": pub.annual_doc(annual),
            "RISK.md": risktables.risk(),
            "SEARCH.md": searchtables.report(),
            "SOURCES.md": sourcetables.report(),
            "EVIDENCE.md": evidencetables.document(),
        }
    )
    files.update(comparison.files(annual))
    files.update(jointtables.files())
    files.update(materials.parameters())
    files.update(allocation.files())
    return files


def links():
    for name in ROOT.glob("*.md"):
        content = name.read_text("utf-8")
        assert "�" not in content
        for path in re.findall(r"\]\(([^)]+)\)", content):
            local = path.split("#", 1)[0]
            if local and not local.startswith("https://"):
                assert (ROOT / local).is_file(), (name.name, local)
    pieces = (ROOT / "README.md").read_text("utf-8")
    tags = (
        *d.OLD,
        "Q_KK_even",
        "J_KK_part50",
        "J_GK_part50",
        "P_5_50_75",
        "P_all_walk_Q_KK_even",
        "U_KK_free_score",
        "U_KK_free_gain",
        "ST_KK_free_reg",
        "J_KK_split_family",
    )
    rows = [a for a in pieces.splitlines() if a.startswith("| ")][1:]
    for line, k in zip(rows, tags, strict=True):
        r = ext.overview().loc[k]
        cols = [s.strip() for s in line.split("|")[2:-1]]
        assert cols == [
            f"{int(r.w)}/{int(r.n)}",
            pub.pc(r.win),
            pub.pc(r.gain),
            pub.pc(r.dd),
            f"{r.sharpe:.3f}",
            pub.pc(r.trigger6),
            pub.pc(r.top3),
        ], (k, line)


def verify():
    plans()
    a = manifests()
    print(
        "验证",
        len(a),
        "阶段",
        sum(b for _, b, _ in a),
        "表",
        sum(n for _, _, n in a),
        "行",
        flush=True,
    )
    for file, data in reports().items():
        assert (ROOT / file).read_bytes().replace(b"\r\n", b"\n") == data, file
    links()
    manifest = json.loads((ROOT / "REVIEW.json").read_bytes())
    assert digest() == manifest
    print("报告、逐年、交易、参数、账实交叉和链接均已验证。")


def digest():
    sources = [
        *ROOT.glob("*.py"),
        *ROOT.glob("*.md"),
        *ROOT.glob("*.csv"),
        ROOT / "local_evidence.json",
        ROOT / "extra_evidence.json",
        ROOT / "other_evidence.json",
        *ROOT.glob("*/manifest.json"),
    ]
    return {
        k.relative_to(ROOT).as_posix(): sha256(
            k.read_bytes().replace(b"\r\n", b"\n")
        ).hexdigest()
        for k in sorted(sources)
    }
