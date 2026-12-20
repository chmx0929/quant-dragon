"""分批局部扩展归档与原 898 个标签的统一入口。旧档案读取顺序不变。"""

from functools import lru_cache

import pandas as pd

from . import extended as ext
from . import suite


def gather(key, tags=None):
    parts = []
    if tags is None or any(not k.startswith("J_") for k in tags):
        parts.append(
            ext.gather(
                key,
                None if tags is None else [k for k in tags if not k.startswith("J_")],
            )
        )
    if tags is None or any(k.startswith("J_") for k in tags):
        src = suite.table(key, "joint")
        parts.append(src if tags is None else src[src.tag.isin(tags)])
    return pd.concat(parts, ignore_index=True)


def split(key, tags):
    out = {k: g for k, g in gather(key, tags).groupby("tag")}
    assert set(out) == set(tags)
    return out


@lru_cache(None)
def overview():
    return gather("overview").set_index("tag", verify_integrity=True)
