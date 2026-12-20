"""仅按提供的策略代号从各阶段只读汇合，防止新结果参与旧阶段选参。"""

from functools import lru_cache

import pandas as pd

from . import portfolios as pf
from . import suite


def gather(key, tags=None):
    selected = None if tags is None else set(tags)
    chunks = []
    for folder, prefix in (("route", "Q_"), ("limits", "U_")):
        if selected is not None and not any(tag.startswith(prefix) for tag in selected):
            continue
        x = suite.table(key, folder)
        if selected is not None:
            x = x[x.tag.isin(selected)]
        chunks.append(x)
    if selected is None or any(not tag.startswith(("Q_", "U_")) for tag in selected):
        chunks.append(pf.gather(key, selected))
    return pd.concat(chunks, ignore_index=True)


def split(key, tags):
    df = gather(key, tags)
    grouped = {name: z for name, z in df.groupby("tag")}
    assert set(grouped) == set(tags)
    return grouped


@lru_cache(None)
def overview():
    v = gather("overview")
    assert not v.tag.duplicated().any()
    return v.set_index("tag")
