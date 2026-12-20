"""以稳定的表内容作为复算依据。文件只写入不存在的本轮研究目录。"""

from __future__ import annotations

import json
from hashlib import sha256
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import pandas as pd

from .inputs import ROOT

SAVED = ROOT / "results"


def rows(df):
    return df.to_csv(index=False, lineterminator="\n", float_format="%.12g").encode(
        "utf-8"
    )


def make(tables):
    zfile = BytesIO()
    items = {}
    meta = {}
    with ZipFile(zfile, "w", compression=ZIP_DEFLATED, compresslevel=6) as z:
        for k in sorted(tables):
            x = tables[k]
            assert isinstance(x, pd.DataFrame) and len(x) > 0 and x.columns.is_unique, k
            data = rows(x)
            name = k + ".csv"
            packed = len(data) > 260000
            if packed:
                zi = ZipInfo(name, (2026, 12, 20, 0, 0, 0))
                zi.compress_type = ZIP_DEFLATED
                z.writestr(zi, data)
            else:
                items[name] = data
            meta[name] = dict(
                place="detail.zip" if packed else ".",
                rows=len(x),
                sha256=sha256(data).hexdigest(),
            )
    if any(x["place"] == "detail.zip" for x in meta.values()):
        items["detail.zip"] = zfile.getvalue()
    items["manifest.json"] = json.dumps(meta, indent=2, sort_keys=True).encode()
    return items


def folder(key):
    assert key.isidentifier() and key.isascii()
    return SAVED / key


def write(key, tables):
    items = make(tables)
    dest = folder(key)
    if dest.exists():
        raise FileExistsError(dest)
    dest.mkdir(parents=True)
    for name, data in items.items():
        with (dest / name).open("xb") as out:
            out.write(data)


def manifest(key):
    return json.loads((folder(key) / "manifest.json").read_bytes())


def raw(key, name):
    root = folder(key)
    entry = manifest(key)[name]
    if entry["place"] == ".":
        buf = (root / name).read_bytes()
    else:
        assert entry["place"] == "detail.zip"
        with ZipFile(root / "detail.zip") as archive:
            buf = archive.read(name)
    buf = buf.replace(b"\r\n", b"\n")
    assert (
        sha256(buf).hexdigest() == entry["sha256"]
        and buf.count(b"\n") == entry["rows"] + 1
    ), (key, name)
    return buf


def get(key, name):
    return pd.read_csv(
        BytesIO(raw(key, name + ".csv")), float_precision="round_trip", low_memory=False
    )


def verify(key):
    index = manifest(key)
    zipped = {f for f, v in index.items() if v["place"] != "."}
    expected = set(index) - zipped | {"manifest.json"}
    if zipped:
        expected.add("detail.zip")
        with ZipFile(folder(key) / "detail.zip") as z:
            assert sorted(z.namelist()) == sorted(zipped)
    assert {p.name for p in folder(key).iterdir()} == expected
    for name in index:
        raw(key, name)
    return len(index), sum(q["rows"] for q in index.values())


def compare(key, tables):
    current = json.loads(make(tables)["manifest.json"])
    frozen = manifest(key)
    assert set(current) == set(frozen)
    for name in current:
        if current[name] != frozen[name]:
            old = raw(key, name).splitlines()
            new = rows(tables[name[:-4]]).splitlines()
            for i, (a, b) in enumerate(zip(old, new)):
                if a != b:
                    raise ValueError((key, name, i, a[:350], b[:350]))
            raise ValueError((key, name, len(old), len(new)))
    return verify(key)
