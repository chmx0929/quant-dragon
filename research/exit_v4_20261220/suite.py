"""每次只读上游固定档案，归档前校验表的摘要、行数和计算条件。"""

from __future__ import annotations

import json
from hashlib import sha256
from io import BytesIO
from zipfile import ZipFile

import pandas as pd

from . import design as d


def raw(key, folder="grid"):
    place = d.HERE / folder
    name = key + ".csv"
    keydata = json.loads((place / "manifest.json").read_text("utf-8"))[name]
    if keydata["place"] == ".":
        buf = (place / name).read_bytes()
    else:
        with ZipFile(place / "detail.zip") as z:
            buf = z.read(name)
    buf = buf.replace(b"\r\n", b"\n")
    assert sha256(buf).hexdigest() == keydata["sha256"], name
    return buf, keydata["rows"]


def table(key, folder="grid"):
    buf, n = raw(key, folder)
    df = pd.read_csv(
        BytesIO(buf),
        float_precision="round_trip",
        low_memory=not (key == "bank" and folder == "spread"),
    )
    assert len(df) == n
    return df


def compute(phase):
    from importlib import import_module

    d.verify()
    source, f = d.b.rebuild()
    t, a, q, opts = d.prepare(source, f)
    unit = import_module("." + phase, __package__)
    if phase in ("grid", "expand", "clocks", "simple", "sprint"):
        return unit.run(t)
    from . import accounts

    env = accounts.Env(t, a, f, q, opts)
    return unit.run(env)
