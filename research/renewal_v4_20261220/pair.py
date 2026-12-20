"""追加组合只从锁定的领涨和突破规则构造。G 处理领涨，H 处理突破。"""

from __future__ import annotations

import numpy as np

from . import catalog, secondary, storage
from . import rules as r

TAGS = {"GH40": "R30894", "GH45": "R30898"}


def components():
    leaders = storage.get("secondary", "leaders")
    x = catalog.read()
    out = {}
    for k, row in TAGS.items():
        group = "soft" if k == "GH40" else "all"
        top = leaders[(leaders.group == group) & (leaders["rank"] == 1)].iloc[0]
        assert "R" + str(top.row) == row
        lead, br = secondary.pair(top, x)
        assert lead.left == x["G45"].left and br.left == x["H45"].left
        assert (
            lead.right == br.right == x["M40"].right
            and lead.funds == br.funds == x["M" + k[-2:]].funds
        )
        out[k] = (lead, br)
    return out


def combine(src, lead, br):
    if lead == br:
        return lead
    last = lead
    plan = {0: lead}
    for i in np.flatnonzero(src.t.code >= 0):
        now = (lead, br)[src.t.leg[i]]
        if now != last:
            plan[int(src.days[i])] = last = now
    return plan


def read(src):
    x = {k: combine(src, *plans) for k, plans in components().items()}
    # 直接从当日分支构建，在有首名的日期与全矩阵按腿选择必须一致。
    for k, (lead, br) in components().items():
        matrix, idx = r.book(src.t, x[k])
        days = src.t.code >= 0
        left = np.array([r.vector(lead), r.vector(br)])
        np.testing.assert_array_equal(matrix[idx[days]], left[src.t.leg[days]])
    return x


def active(plan, src, signal):
    if isinstance(plan, dict):
        return plan[max(k for k in plan if k <= src.days[signal])]
    return plan


def archived(table):
    x = storage.get("supplement", table)
    return x[x.tag.isin(TAGS.values())].replace(
        {"tag": {b: a for a, b in TAGS.items()}}
    )
