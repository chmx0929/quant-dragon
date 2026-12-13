"""历史滚动诊断，每次仅用基础网格之前两年从空仓开始的年度成绩。不能替代封存验证。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .census import evidence
from .common import OUT, PRIMARY, RULE, describe, save


def grade(a, y):
    prev = [f"{y - offset}_" for offset in (2, 1)]
    n = sum(a[v + "closed"].to_numpy(int) for v in prev)
    days = sum(a[v + "entry_days"].to_numpy(int) for v in prev)
    wins = sum(a[v + "wins"].to_numpy(int) for v in prev)
    r1, r2 = [a[v + "total"].to_numpy(float) for v in prev]
    dd = np.maximum(*[a[v + "dd"].to_numpy(float) for v in prev])
    annual = (np.sqrt((1 + r1 / 100) * (1 + r2 / 100)) - 1) * 100
    rate = wins / np.maximum(1, n)
    z = 1.645
    bound = (wins + z * z / 2 - z * np.sqrt(wins * (1 - rate) + z * z / 4)) / (
        n + z * z
    )
    score = (
        np.minimum(annual, 80)
        + 0.6 * (100 * bound - 50)
        - 0.65 * dd
        + 0.2 * np.clip(np.minimum(r1, r2), -40, 30)
    )
    score[n == 0] = -100.0
    passed = (
        (n >= 60) & (days >= 30) & (rate >= 0.50) & (dd <= 35) & (r1 > 0) & (r2 > 0)
    )
    return score, passed


def walk(threads=1):
    evidence()
    report = []
    annual = {}
    for y in range(2024, 2027):
        shortlist = []
        needed = [
            f"{i}_{k}"
            for i in range(y - 2, y)
            for k in ("total", "dd", "closed", "wins", "entry_days")
        ]
        for ev in range(4):
            by = []
            allow = []
            for src in PRIMARY:
                path = OUT / f"history_grid_{src}_{ev}.parquet"
                a = pd.read_parquet(path, columns=[*RULE, *needed])
                score, passed = grade(a, y)
                by.append(score)
                allow.append(passed)
            cross = 0.7 * np.minimum(*by) + 0.3 * np.maximum(*by)
            if len(cross) % 24 or not (a.groupby(list(RULE[:-2])).size() == 24).all():
                raise ValueError("邻域行不完整")
            neighbor = np.repeat(np.median(cross.reshape(-1, 24), axis=1), 24)
            a["prior_score"] = 0.7 * cross + 0.3 * neighbor
            a["eligible"] = np.logical_and.reduce(allow)
            a["position"] = np.arange(len(a))
            shortlist.append(a[[*RULE, "prior_score", "eligible", "position"]])
        table = pd.concat(shortlist, ignore_index=True)
        eligible = table[table.eligible]
        if not len(eligible):
            raise ValueError("历史窗口无合格行")
        ranked = eligible.sort_values("prior_score", ascending=False, kind="stable")
        pick = ranked.iloc[0]
        rule = {k: int(pick[k]) for k in RULE}
        annual[str(y)] = dict(rule=rule, desc=describe(rule), passing=len(eligible))
        # 确定排序和身份后才读取下一年的结果。
        years = [f"{y}_{k}" for k in ("total", "dd", "closed", "wins", "open")]
        for src in PRIMARY:
            actual = pd.concat(
                [
                    pd.read_parquet(
                        OUT / f"history_grid_{src}_{e}.parquet", columns=years
                    )
                    for e in range(4)
                ],
                ignore_index=True,
            )
            r = actual.loc[ranked.index[0]]
            w = r[f"{y}_wins"]
            n = r[f"{y}_closed"]
            check = actual.loc[ranked.index, f"{y}_total"]
            report.append(
                dict(
                    year=y,
                    source=src,
                    **rule,
                    candidates=len(ranked),
                    prior_score=pick.prior_score,
                    closed=n,
                    win=w * 100 / n if n else None,
                    total=r[f"{y}_total"],
                    dd=r[f"{y}_dd"],
                    open=r[f"{y}_open"],
                    median=check.median(),
                    positive=(check > 0).mean() * 100,
                    top20_median=check.head(20).median(),
                    positive20=int((check.head(20) > 0).sum()),
                )
            )
    save(OUT / "walk.json", annual)
    pd.DataFrame(report).to_csv(OUT / "walk.csv", index=False, encoding="utf-8-sig")
