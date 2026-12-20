"""一份对照目录。旧方案用未改动的市况列，新增方案用本轮的市场均值。"""

from __future__ import annotations

from .. import catalog
from .. import common as c
from ..independent_exit import archive as previous
from ..independent_exit.diagnostics import variants
from ..inputs import OLD
from . import archive, grid

CONTROL = (*OLD, "GH40", "GH45", "M40", "P45", "D6_45", "D7_45", "Past")
NEW = (*grid.LABELS, "FA", "FB", "FR", "MaxA", "MaxR")
ALL = (*CONTROL, *NEW)
BENCH = ("v4", "KK4", "L45_U", "GH40", "GH45")
CUTS = (20230410, 20250116)


def dictionary(src, config=None):
    if config is None:
        config = archive.read("search", "config")
    plans = {
        **c.base(src),
        **catalog.read(),
        **variants(src, previous.read("search", "config")),
        **grid.schedules(src, config),
    }
    return {k: plans[k] for k in ALL}


def books(src, config=None):
    smooth = grid.factors(src)
    for k, p in dictionary(src, config).items():
        yield k, smooth if k in NEW else src, p


def distinct(src, config=None):
    """完全相同的计划仅计算一次，副本标签仍保留在主表。"""
    result = {}
    for k, s, p in books(src, config):
        for key, (old, plan) in result.items():
            if (key in NEW) == (k in NEW) and p == plan:
                break
        else:
            result[k] = (s, p)
    return result
