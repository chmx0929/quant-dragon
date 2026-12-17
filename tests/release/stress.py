"""代表方案的局部敏感性、去年度和多起点检验。仅用于检验，不能从这里挑参。"""

from dataclasses import replace
import numpy as np
import pandas as pd
from .simulation import read, walk, replay, inputs, MODES
from .search import score, shortlist
from .study import save


def tests(p):
    yield "same", 0, p
    for a in (4, 4.5, 5.5, 6):
        yield "ma", a, replace(p, ma=a)
    for a in (0, -25, -40, -60, -75, -100):
        yield "cap", a, replace(p, a_cap=a)
    for a in (0, 8, 10, 11, 13, 14, 16):
        yield "profit", a, replace(p, b_profit=a)
    for a in (5, 7):
        yield "hold", a, replace(p, a_hold=a)
    for a in (2, 4):
        yield "trail", a, replace(p, b_trail=a)
    if p.risk:
        yield "off", 0, replace(p, risk=0, k=0)
        if p.risk == 1:
            for k in (8, 10, 11, 13, 14, 16):
                yield "window", k, replace(p, k=k)
    else:
        for k in (10, 12, 14):
            yield "dynamic", k, replace(p, risk=1, k=k)


def run():
    data = read()
    args = inputs(data)
    days = args[0]
    finish = len(days)
    lo = days.searchsorted(20200101)
    month = days // 100
    starts = np.flatnonzero((month != np.roll(month, 1)) & (days <= 20250116))
    records = []
    shifts = []
    drop = []
    for k, p in shortlist().items():
        if k not in ("v3", "ma5", "both", "risk1_ma", "risk2_ma", "discount_ma"):
            continue
        for mode in (0, 1):
            if k != "v3":
                for flag, val, variant in tests(p):
                    v, dd, n, w, _, _ = walk(
                        *args, lo, finish, mode, variant.vector(), False
                    )
                    records.append(
                        dict(
                            name=k,
                            mode=MODES[mode],
                            flag=flag,
                            value=val,
                            n=n,
                            win=w / n,
                            gain=v - 1,
                            dd=dd,
                            score=score(v, dd, n, w, finish - lo),
                        )
                    )
            for start in starts:
                v, dd, n, w, _, _ = walk(*args, start, finish, mode, p.vector(), False)
                shifts.append(
                    dict(
                        name=k,
                        mode=MODES[mode],
                        start=days[start],
                        n=n,
                        win=w / n,
                        gain=v - 1,
                        dd=dd,
                        score=score(v, dd, n, w, finish - start),
                    )
                )
            # 各年按完整路径的日对数净值差归因，移除某年的贡献不改变后续信号/账户。
            path = replay(data, p, mode=MODES[mode])
            ret = np.log(path.nav).diff().fillna(np.log(path.nav.iloc[0]))
            for y in sorted(set(path.index // 10000)):
                compounded = np.exp(ret[path.index // 10000 != y].sum()) - 1
                drop.append(dict(name=k, mode=MODES[mode], removed=y, gain=compounded))
    save("perturb.csv", pd.DataFrame(records))
    save("origins.csv", pd.DataFrame(shifts))
    save("omit.csv", pd.DataFrame(drop))
    for frame in [pd.DataFrame(shifts), pd.DataFrame(drop)]:
        r = frame[frame["mode"] == "matched"]
        key = "start" if "start" in r else "removed"
        t = r.pivot(
            index=key, columns="name", values="score" if key == "start" else "gain"
        )
        if key == "removed":
            print(t.round(2).to_string())
        for x in ("v3", "both"):
            print(key, x, len(t), (t.sub(t[x], axis=0) > 1e-10).sum().to_dict())


if __name__ == "__main__":
    run()
