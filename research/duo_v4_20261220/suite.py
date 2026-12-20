"""把搜索、逐日合账和反证拆成独立过程，复用结果前验证档案。"""

from __future__ import annotations

import json
from hashlib import sha256
from io import BytesIO
from zipfile import ZipFile

import pandas as pd

from . import allocation, separate, sizing, surface, wider
from . import basis as b


def raw(key, folder="search"):
    place = b.HERE / folder
    name = key + ".csv"
    keydata = json.loads((place / "manifest.json").read_text("utf-8"))[name]
    if keydata["place"] == ".":
        buf = (place / name).read_bytes()
    else:
        with ZipFile(place / "detail.zip") as z:
            buf = z.read(name)
    assert sha256(buf).hexdigest() == keydata["sha256"], name
    return buf, keydata["rows"]


def table(key, folder="search"):
    buf, n = raw(key, folder)
    df = pd.read_csv(BytesIO(buf), float_precision="round_trip")
    assert len(df) == n
    return df


def configurations(q, read=table, with_parts=True):
    opts = surface.choices(read("picks"), q)
    opts.update(wider.choices(read("wide_picks"), read("wide_solos")))
    opts.update(sizing.choices(read("size_picks")))
    opts.update(allocation.settings(opts, q))
    if with_parts:
        opts.update(separate.choices(read("sep_picks")))
    return opts


def run(a, f, q):
    print("主网格按训练、注册制、长期和近期重算。", flush=True)
    x = surface.search(a, q)
    x.update(wider.execute(a, q))
    x.update(sizing.run(a, f, q, x["picks"]))
    opts = configurations(q, x.__getitem__, False)
    print("比较资金复位、动态配比、回撤调整和分支独立。", flush=True)
    x.update(allocation.evidence(a, q, opts))
    x.update(separate.run(a, f, q)[1])
    return x, {
        "allocation",
        "guard",
        "guard_dates",
        "size_lexicon",
        "wide_solos",
        "sep_rules",
    }


def compute(phase):
    b.plan()
    q = b.inputs()
    a, f = b.rebuild()
    if phase == "search":
        return run(a, f, q)
    opts = configurations(q)
    a, _ = separate.shapes(a, f, q)
    if phase == "accounts":
        from . import reports

        return reports.run(a, f, q, opts)
    if phase == "stress":
        from . import stress

        return stress.run(a, f, q, opts)
    if phase == "inference":
        from . import inference

        return inference.run(a, f, q, opts)
    if phase == "exits":
        from . import exit_report

        return exit_report.run(a, f, q, opts)
    if phase == "defensive":
        from . import defense_report

        return defense_report.run(a, f, q, opts)
    if phase == "rotation":
        from . import rotation_report

        return rotation_report.run(a, f, q, opts)
    if phase == "challenge":
        from . import challenge

        return challenge.run(a, f, q, opts)
    if phase == "attribution":
        from . import attribution

        return attribution.run(a, f, q, opts)
    if phase == "sequence":
        from . import sequence

        return sequence.run(a, f, q, opts)
    raise ValueError(phase)
