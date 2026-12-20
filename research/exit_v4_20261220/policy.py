"""从各搜索阶段校验后的参数表恢复可执行方案。切换使用信号日规则，已入场部分绝不换规则。"""

from __future__ import annotations

from functools import lru_cache

from . import design as d
from . import suite

PICK = {
    "M": ("grid", "picks", "legs"),
    "X": ("expand", "broad", "offers"),
    "C": ("clocks", "timers", "options"),
}
BASE = {k: d.baseline(fam) for k, fam in zip(d.OLD[-2:], d.FAMILY, strict=True)}
BASE["H_Kpair"] = d.Pair(BASE["Four_H_Kpair"].left, BASE["Four_H_Kpair"].right)
GROUPS = {
    "M": "main fixed whole both all one6 equal clean_peak clean_sharpe clean_gain clean_plateau without_joint",
    "X": "main peak_main whole fixed both one6 main_low equal static top gain sr",
    "C": "main peak_main main_low both whole mixed dual dual_whole dual_split main_gain main_sr high_raw high_sr",
}
SEQUENCE = {
    "M": "main whole both fixed all one6 without_joint",
    "X": "main whole one6 top fixed both",
    "C": "main whole dual dual_split dual_whole mixed both main_low",
}


def leg(record):
    p = d.Leg(
        **{
            k: (
                float(record[k])
                if k in ("stop", "take", "lock", "pull", "win1", "loss1", "win2")
                else int(record[k])
            )
            for k in d.Leg._fields
            if k in record
        }
    )
    return d.check(p)


@lru_cache(None)
def catalog(code):
    folder, key, legs = PICK[code]
    data = suite.table(key, folder).set_index(["window", "family", "kind"])
    u = suite.table(legs, folder)
    if code == "M":
        u["window"] = "all"
    book = {(x["window"], x["arm"], x["idx"]): leg(x) for x in u.to_dict("records")}
    assert len(book) == len(u)
    return data, book


def select(code, family, kind="main", window="reg"):
    rows, book = catalog(code)
    v = rows.loc[window, family, kind]
    scope = window if code != "M" else "all"
    a, b = d.FAMILY[family]
    p = d.Pair(
        book[scope, a, int(v.idx_a)],
        book[scope, b, int(v.idx_b)],
        int(v.middle),
        int(v["shift"]),
        int(v.get("span", 4)),
    )
    assert p.left.life == v.la and p.right.life == v.lb
    return p


def walk(code, family, kind):
    return {day: select(code, family, kind, k) for k, day in d.b.EFFECTIVE.items()}


def catalog_all():
    out = {}
    for code, kinds in GROUPS.items():
        rows, _ = catalog(code)
        for family in d.FAMILY:
            for kind in kinds.split():
                if ("reg", family, kind) in rows.index:
                    tag = f"{code}_{family}_{kind}"
                    out[tag] = select(code, family, kind)
            for kind in SEQUENCE[code].split():
                if all((k, family, kind) in rows.index for k in d.b.EFFECTIVE):
                    path = walk(code, family, kind)
                    out[f"Walk_{code}_{family}_{kind}"] = path
                    out[f"Cold_{code}_{family}_{kind}"] = path[d.b.G]
            for window in ("recent", "long"):
                out[f"{window}_{code}_{family}"] = select(code, family, window=window)
    for key in d.FAMILY:
        out[f"Fixed_{key}"] = d.baseline(key, 5, 7)
    return out
