"""离线复算冻结的开发网格、对照、压力和 v4 账本。所有结果逐表比对。"""

from . import (
    simulation,
    search,
    study,
    stress,
    fragility,
    reconcile,
    livecheck,
    prefix,
    tables,
)
import json


def main():
    if not __debug__:
        raise RuntimeError("请使用未关闭断言的 Python")
    simulation.compare()
    res = search.summarize(simulation.read(), list(search.grid()))
    assert json.loads(search.DEVELOP.read_bytes()) == res
    print(
        res["trials"],
        "configurations",
        res["filter_pass"],
        "passed initial screen",
        flush=True,
    )
    study.save("outcomes.csv", study.study())
    study.save("annual.csv", study.annual(simulation.read(), search.shortlist()))
    stress.run()
    fragility.diagnostics()
    reconcile.main()
    livecheck.verify()
    prefix.verify()
    tables.verify()
    print("v4 release verification OK")


if __name__ == "__main__":
    main()
