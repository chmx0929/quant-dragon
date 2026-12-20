"""将最后的时间重选账附加到逐日复核。各轮选优始终只使用本轮或更早的输入。"""

from functools import lru_cache

import pandas as pd

from . import combined, suite
from .publication import ROLLED


def gather(key, tags=None):
    parts = []
    if tags is None or any(tag not in ROLLED for tag in tags):
        parts.append(
            combined.gather(
                key,
                None if tags is None else [tag for tag in tags if tag not in ROLLED],
            )
        )
    if tags is None or any(tag in ROLLED for tag in tags):
        v = suite.table(key, "roll")
        parts.append(v if tags is None else v[v.tag.isin(tags)])
    return pd.concat(parts, ignore_index=True)


def split(key, tags):
    out = {tag: x for tag, x in gather(key, tags).groupby("tag")}
    assert set(out) == set(tags)
    return out


@lru_cache(None)
def overview():
    return gather("overview").set_index("tag", verify_integrity=True)
