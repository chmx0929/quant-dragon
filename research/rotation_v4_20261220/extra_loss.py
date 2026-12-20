"""在相同组合买入日下，复核二级门、较严格门和极端参数的尾部路径。"""

from . import catalog, challenge, stress


def run(data):
    x = challenge.focus()
    fixed = catalog.from_archive((*catalog.OLD, "H10"))
    group = {
        **fixed,
        **{
            k: x[k]
            for k in (
                "U",
                "U80",
                "U80_hold",
                "T30",
                "T_cash",
                "H80",
                "P95",
                "Fixed67",
                "H_bridge",
            )
        },
    }
    return stress.exhaustive(data, group)
