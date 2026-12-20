"""重点组合同时失去两次、三次买入机会。所有对照共用同一拒买日期。"""

from . import catalog, stress


def run(data):
    return stress.exhaustive(data, catalog.from_archive(catalog.DROPS))
