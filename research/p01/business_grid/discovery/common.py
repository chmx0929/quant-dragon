"""研究边界及可核对的文件写入。"""

from hashlib import sha256
from pathlib import Path
import json
from ..settings import OUT, check

ROOT = OUT / "discovery"


def init():
    check()
    ROOT.mkdir(exist_ok=True)


def digest(path):
    with Path(path).open("rb") as f:
        obj = sha256()
        for part in iter(lambda: f.read(2**20), b""):
            obj.update(part)
        return obj.hexdigest()


def dump(path, obj):
    path = ROOT / path
    path.parent.mkdir(exist_ok=True, parents=True)
    tmp = path.with_suffix(path.suffix + ".work")
    tmp.write_text(
        json.dumps(obj, indent=2, ensure_ascii=False, allow_nan=False), encoding="utf-8"
    )
    tmp.replace(path)


def table(path, frame, *, index=False):
    path = ROOT / path
    path.parent.mkdir(exist_ok=True, parents=True)
    tmp = path.with_suffix(path.suffix + ".work")
    if path.suffix == ".csv":
        frame.to_csv(tmp, encoding="utf-8-sig", index=index)
    else:
        frame.to_parquet(tmp, index=index, compression="zstd")
    tmp.replace(path)
