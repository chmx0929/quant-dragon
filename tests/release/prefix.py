"""逐日截断。T 后的信号、行情不可访问，交易只能使用抵达该日时已知的价格。"""

import numpy as np
from .simulation import read, walk, inputs
from .search import shortlist


def truncated(d, start, mode, policy):
    args = inputs(d)
    dates, legs, ma, q = args
    lo = dates.searchsorted(start)
    vector = policy.vector()
    trace = walk(*args, lo, len(dates), mode, vector, True)[-1]
    # 以全 NaN 起步，仅恢复当日及此前的日线。样本行包含较长的未来窗口，不能整行解封。
    visible = np.full_like(q, np.nan)
    for t in range(lo, len(dates)):
        visible[t, :6] = q[t, :6]
        origin = np.arange(max(lo, t - 48), t)
        visible[origin, t - origin + 5] = q[origin, t - origin + 5]
        stop = t + 1
        actual = walk(
            dates[:stop],
            legs[:stop],
            ma[:stop],
            visible[:stop],
            lo,
            stop,
            mode,
            vector,
            True,
        )[-1]
        if not np.array_equal(actual, trace[: stop - lo]):
            raise AssertionError(("逐日截断不一致", start, mode, dates[t]))
    return len(trace)


def verify():
    count = rows = 0
    p = shortlist()["risk1_ma"]
    for old, starts in [
        (False, (20170101, 20200101, 20220101, 20240101, 20250116)),
        (True, (20110101,)),
    ]:
        d = read(old)
        for start in starts:
            for mode in (0, 1):
                n = truncated(d, start, mode, p)
                count += n
                rows += n * (n + 1) // 2
    print("checked", count, "prefixes and", rows, "ledger rows")
    return count, rows


if __name__ == "__main__":
    verify()
