"""仅识别本目录下的追加试验。文件内容按解压后的 CSV 比对。"""

import json
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import pandas as pd

from .. import storage

ROOT = Path(__file__).resolve().parent


def path(phase):
    if phase not in (
        "search",
        "details",
        "stress",
        "dependence",
        "resilience",
        "trials",
        "stability",
        "verification",
        "regimes",
        "intraday",
        "context",
        "review",
        "failures",
    ):
        raise KeyError(phase)
    return ROOT / phase


def index(phase):
    return json.loads((path(phase) / "manifest.json").read_bytes())


def raw(phase, name):
    key = name + ".csv"
    obj = index(phase)[key]
    p = path(phase)
    if obj["place"] == ".":
        data = (p / key).read_bytes().replace(b"\r\n", b"\n")
    else:
        assert obj["place"] == "detail.zip"
        with ZipFile(p / "detail.zip") as z:
            data = z.read(key)
    assert data.count(b"\n") == 1 + obj["rows"]
    assert sha256(data).hexdigest() == obj["sha256"], key
    return data


def read(phase, name):
    return pd.read_csv(
        BytesIO(raw(phase, name)), low_memory=False, float_precision="round_trip"
    )


def compare(phase, tables=None):
    info = index(phase)
    if tables is not None:
        assert set(tables) == {k[:-4] for k in info}
    for name in info:
        k = name[:-4]
        original = raw(phase, k)
        if tables is not None:
            now = storage.rows(tables[k])
            if now != original:
                for j, (x, y) in enumerate(
                    zip(original.splitlines(), now.splitlines())
                ):
                    if x != y:
                        raise ValueError((k, j, x[:150], y[:150]))
                raise ValueError((k, len(original), len(now)))
    names = {k for k, v in info.items() if v["place"] != "."}
    if names:
        with ZipFile(path(phase) / "detail.zip") as z:
            assert sorted(names) == sorted(z.namelist())
    assert set(p.name for p in path(phase).iterdir()) == (set(info) - names) | {
        "manifest.json"
    } | ({"detail.zip"} if names else set())
    print(
        phase,
        len(info),
        "张表",
        sum(v["rows"] for v in info.values()),
        "行",
        flush=True,
    )


def manifest():
    files = [
        *ROOT.glob("*.py"),
        *ROOT.glob("*.md"),
        *ROOT.glob("*/*.json"),
        ROOT.parent / "checksums.json",
        ROOT.parent / "independent_exit" / "checksums.json",
    ]
    return {
        str(p.relative_to(ROOT.parent).as_posix()): sha256(
            p.read_bytes().replace(b"\r\n", b"\n")
        ).hexdigest()
        for p in sorted(files)
    }
