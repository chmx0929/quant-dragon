"""原子发布本地只读行情快照。"""
import os
import pickle
import tempfile
from pathlib import Path


def write_pickle(path, value):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as fh:
        tmp = Path(fh.name)
    try:
        with tmp.open("wb") as fh:
            pickle.dump(value, fh)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
