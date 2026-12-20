"""对照公开的 Markdown 年度单元格、账本、主清单和个别故障证据。所有读取均为离线。"""

from __future__ import annotations

import json
import re
from hashlib import sha256
from zipfile import ZipFile

import numpy as np
import pandas as pd

from research.board_v4_20261220.joint import simulate
from research.regime_v4_20261219 import panel

from .designs import HERE, MAIN, G, Lab, R, S, V, decode
from .edge import daily_equal
from .multiple import monthly, signs


def read(key, folder="results"):
    path = HERE / folder
    filename = key + ".csv"
    if (path / filename).exists():
        return pd.read_csv(path / filename)
    with ZipFile(path / "detail.zip") as bundle, bundle.open(filename) as z:
        return pd.read_csv(z)


def both(key):
    return pd.concat([read(key), read(key, "benchmark_results")], ignore_index=True)


def files():
    total = 0
    for folder in ("results", "benchmark_results"):
        directory = HERE / folder
        spec = json.loads((directory / "manifest.json").read_bytes())
        with ZipFile(directory / "detail.zip") as bundle:
            assert set(bundle.namelist()) == {
                name for name, v in spec.items() if v["place"] != "."
            }
            for name, entry in spec.items():
                raw = (
                    (directory / name).read_bytes().replace(b"\r\n", b"\n")
                    if entry["place"] == "."
                    else bundle.read(name)
                )
                assert sha256(raw).hexdigest() == entry["sha256"], name
                total += 1
    for doc in HERE.glob("*.md"):
        for target in re.findall(r"\]\(([^)]+)\)", doc.read_text("utf8")):
            if target.startswith(("http", "#")):
                continue
            assert (HERE / target.split("#")[0]).exists(), (doc, target)
    return total


def tables():
    yearly = both("annual")
    points = yearly.set_index(["origin", "mode", "tag", "year"])
    assert points.index.is_unique
    names = {
        "线上 v4": V,
        "原 S": S,
        "主网格冠军": "Best",
        "成交压力优选": "Safety",
        "跨期压力优选": "AllWeather",
        "双估价优选": "Stable",
        "双估价跨期": "Balance",
        "线上对照 185195": "Screen",
        "两估价滚动": "walk",
        "八组滚动": "walk_fixed",
        "压力滚动": "walk_stress",
    }
    count = 0
    for title in ("ANNUAL.md", "README.md"):
        text = (HERE / title).read_text("utf8")
        origin, mode = G, "matched"
        focus = False
        for row in text.splitlines():
            if row.startswith("## ") or title == "README.md" and row.startswith("### "):
                origin = (
                    MAIN
                    if "2020 年起" in row
                    else R
                    if "2025-01-16" in row
                    else 20110101
                    if "2011 至" in row
                    else G
                )
                mode = "direct" if "停用早期" in row else "matched"
            if not row.startswith("|"):
                focus = False
                continue
            tokens = [s.strip() for s in row.strip("|").split("|")]
            if tokens[0] == "年度":
                cols = [names.get(s, s) for s in tokens[1:]]
                focus = True
            elif focus and not tokens[0].startswith("---"):
                year = 0 if tokens[0] == "全段" else int(tokens[0][:4])
                for entry, k in zip(tokens[1:], cols, strict=True):
                    v = points.loc[(origin, mode, k, year)]
                    expect = (
                        f"{v.win * 100:.2f} / {v.gain * 100:+,.2f} / {v.dd * 100:.2f}"
                    )
                    assert entry == expect, (
                        title,
                        origin,
                        mode,
                        year,
                        k,
                        entry,
                        expect,
                    )
                    count += 1
    assert count > 900
    return count


def verify():
    nt = files()
    nc = tables()
    lab = Lab.from_panel(panel.restore(False))
    q = {k: v for k, v in lab.fixed().items() if k in (V, S, "D2", "W")}
    record = read("shortlist", "benchmark_results")
    assert (record.passes == 15).sum() == 1 and record.id.iat[0] == 185195
    q["Screen"] = lab.make(decode(int(record.id.iat[0])))
    d = daily_equal(lab, q)
    z = d[
        (d.start == G)
        & (d["mode"] == "matched")
        & (d.base == "D2")
        & (d.tag == "Screen")
    ].iloc[0]
    np.testing.assert_allclose([z.actual, z.gain], [0.1351, 7.3011], atol=0.00005)
    sig = signs(15)
    original = monthly(q, "Screen", G).reshape(15, 3).sum(axis=1)
    env = read("envelope")
    mask = env["mask"].to_numpy(int)
    assert np.array_equal(mask, np.arange(32768))
    difference = (sig @ original) - env[V].to_numpy()
    one = (difference >= difference[0] - 1.0e-9).mean()
    all_profiles = (env.max_raw - env[V] >= difference[0] - 1.0e-9).mean()
    assert round(100 * one, 2) == 18.15 and round(100 * all_profiles, 2) == 99.88
    for k, first, code, last in [
        (V, 20241021, "603136.SH", 20241029),
        ("Screen", 20241017, "000731.SZ", 20241025),
    ]:
        f = simulate(q[k], G, ((20241015, 0),))
        days = lab.days[lab.days >= G]
        buy = np.flatnonzero((days > 20241015) & (f[:, 10] > 0))[0]
        sell = np.flatnonzero((days > 20241015) & (f[:, 3] > 0))[0]
        assert days[buy] == first and days[sell] == last
        assert lab.a.x.stocks[abs(int(f[buy, 13]))] == code
        source = read("once", "benchmark_results")
        u = source[
            (source.start == G)
            & (source.tag == k)
            & (source.side == 0)
            & (source.day == 20241015)
        ]
        np.testing.assert_allclose(u.gain.iat[0], f[-1, 0] - 1, atol=1e-10)
    print(
        f"核对 {nt} 张表、{nc} 个年度及全段单元格、185195 共同换号与等日均仓位、嘉澳环保漏单路径。",
        flush=True,
    )
