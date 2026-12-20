"""一次读取已封存决策，按时间顺序分别建立冷启动与延续两种账。"""

from __future__ import annotations
import hashlib
import numpy as np
import pandas as pd
from .lock import read_lock
from .switching import LabBook
from .inputs import load
from .engine import metrics, simulate
from .panel import OUT

COLD = {
    20170101: "full",
    20200101: "standard",
    20220101: "from22",
    20240101: "test",
    20250116: "direct",
    20110101: "early",
}
ASSUME = ("matched", "direct_only")


def select(all_policies=False):
    return {
        k: v
        for k, v in read_lock()["candidates"].items()
        if all_policies or v["role"] != "contrast"
    }


def persist(name, rows):
    tab = pd.DataFrame(rows)
    tab.to_csv(
        OUT / f"{name}.csv",
        encoding="utf-8-sig",
        index=False,
        float_format="%.12g",
        lineterminator="\n",
    )
    return tab


def book_of(early=False):
    read_lock()
    x = load(early)
    return LabBook(x.section(20110101) if early else x)


def prepare(b, all_policies=False, verify=True):
    items = select(all_policies)
    schedules = {}
    for name, r in items.items():
        p = b.plan(r["policy"])
        if verify and b.x.days[0] == 20170103:
            nav = np.stack(
                [
                    simulate(b.x, p, end=20231231, mode=mode).nav.to_numpy()
                    for mode in ASSUME
                ]
            )
            assert hashlib.sha256(nav).hexdigest() == r["dev_nav_hash"], name
        schedules[name] = p
    return schedules


def window(f, lo=0, hi=99999999):
    begin, end = f.index.searchsorted([lo, hi + 1])
    prior = f.nav.iloc[begin - 1] if begin else 1.0
    a = f.iloc[begin:end]
    result = metrics(a, prior)
    result.update(
        first=int(a.index[0]),
        last=int(a.index[-1]),
        final_asset=int(a.held.iloc[-1]),
        final_order=int(a.order.iloc[-1]),
    )
    return result


def edge(tab, keys):
    z = tab[tab.code == "V4"].set_index(keys)
    for k in ["score", "gain", "win", "dd"]:
        ref = tab.set_index(keys).index.map(z[k]).to_numpy()
        tab[f"diff_{k}"] = tab[k] - ref
    tab["diff_log"] = np.log1p(tab.gain) - np.log1p(tab.gain - tab.diff_gain)
    return tab


def main():
    rows = []
    years = []
    agenda = []
    for early in (False, True):
        b = book_of(early)
        plans = prepare(b, all_policies=True)
        x = b.x
        for code, r in select(True).items():
            if "switch" in r["policy"]:
                for year, actions in b.schedule(r["policy"]["switch"]).items():
                    agenda.append(
                        dict(
                            code=code,
                            year=year,
                            selected="+".join(actions) or "V4",
                            **{
                                item["group"]: item["value"]
                                for item in b.runs
                                if item["year"] == year
                            },
                        )
                    )
        for start, period in COLD.items():
            if (start < 20170101) != early:
                continue
            for code, p in plans.items():
                for mode in ASSUME:
                    f = simulate(x, p, start=start, mode=mode)
                    tags = dict(code=code, mode=mode, origin=start)
                    rows.append(dict(**tags, period=period, **window(f)))
                    if period in ("full", "standard", "test", "direct", "early"):
                        for y in np.unique(f.index // 10000):
                            years.append(
                                dict(
                                    **tags,
                                    year=int(y),
                                    **window(f, y * 10000 + 101, y * 10000 + 1231),
                                )
                            )
                    if period in ("full", "standard"):
                        for sub, lo, hi in [
                            ("carry24", 20240101, 20261231),
                            ("carry25", 20250116, 20261231),
                            ("development", 20170101, 20231231),
                            ("pre24", 20200101, 20231231),
                        ]:
                            if sub == "development" and start > 20170101:
                                continue
                            rows.append(dict(**tags, period=sub, **window(f, lo, hi)))
        print("已验证", x.days[[0, -1]], len(plans), "份方案及对照", flush=True)
    persist("annual_switch", agenda)
    persist("yearly", edge(pd.DataFrame(years), ["mode", "origin", "year"]))
    t = persist("summary", edge(pd.DataFrame(rows), ["mode", "origin", "period"]))
    for window_name in ("test", "direct", "standard"):
        z = t[(t.period == window_name) & (t.code.isin(select()))]
        a = z[z["mode"] == "matched"].set_index("code")[
            ["w", "n", "win", "gain", "dd", "diff_score"]
        ]
        for k in ("gain", "dd", "diff_score"):
            a["d_" + k] = z[z["mode"] == "direct_only"].set_index("code")[k]
        print(window_name, a.round(4).to_string(), sep="\n", flush=True)


if __name__ == "__main__":
    main()
