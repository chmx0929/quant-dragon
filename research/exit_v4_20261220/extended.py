"""资金分配后验证使用独立读表入口，不能进入先前的选优阶段。"""

from functools import lru_cache

import pandas as pd

from . import allpaths as ap
from . import suite


def gather(key, tags=None):
    out = []
    if tags is None or any(not k.startswith("P_") for k in tags):
        out.append(
            ap.gather(
                key,
                None if tags is None else [k for k in tags if not k.startswith("P_")],
            )
        )
    if tags is None or any(k.startswith("P_") for k in tags):
        src = suite.table(key, "funds")
        out.append(src if tags is None else src[src.tag.isin(tags)])
    return pd.concat(out, ignore_index=True)


def split(key, tags):
    z = {k: v for k, v in gather(key, tags).groupby("tag")}
    assert set(z) == set(tags)
    return z


@lru_cache(None)
def overview():
    return gather("overview").set_index("tag", verify_integrity=True)
