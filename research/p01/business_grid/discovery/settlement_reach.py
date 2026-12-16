"""核对历史换股修订覆盖的交易。按可能开仓日期取交集，避免用退出规则修剪候选。"""

import numpy as np
import pandas as pd
from . import (
    catalog_change as cc,
    catalog_source as cs,
    early_settlement as es,
    joint_input as ji,
    nested,
    relearn as rl,
)
from .common import init, digest, dump, table
from ..settings import require

DIR = es.DIR / "exposure"


def risk_dates():
    folder = es.DIR / "past"
    with np.load(nested.read(folder, "update.npz")) as u:
        codes = u["codes"]
        days = u["days"]
    table0 = pd.read_csv(nested.read(folder, "history.csv"), dtype={"delist": str})
    table0 = table0.loc[table0.kind.eq("换股")]
    limit = np.full(len(codes) + 1, len(days) + 1, np.int32)
    for r in table0.itertuples():
        require(codes[r.j] == r.code and r.delist in days, "换股日或股票变化")
        limit[r.j] = np.searchsorted(days, r.delist)
    return days, codes, limit


def reaches(pick, sold, limit):
    require(
        pick.shape == sold.shape
        and np.all((pick >= 0) | (sold < 0))
        and np.all((pick >= -1) & (pick < len(limit) - 1)),
        "开仓索引错误",
    )
    return int(np.count_nonzero(sold >= limit[pick]))


def catalog(days, codes, limit):
    labels, items = cc.source()
    tape = cs.load(cs.DIR / "past")
    book = pd.read_csv(rl.guarded.DIR / "switch/early_menu/experts.csv")
    require(
        np.array_equal(tape.days, days) and np.array_equal(tape.codes, codes),
        "原始日历不同",
    )
    with np.load(nested.read(cs.DIR / "past", "events.npz")) as x:
        events = x["events"]
    risk = np.flatnonzero(tape.sold.max(1) >= limit[events[:, 1]])
    matched = (limit[events[risk, 1]] < len(days)).all()
    require(matched, "标识无效")
    t = np.nonzero(np.isin(tape.status, risk).any(axis=(0, 2)))[0]
    require(len(t) > 0, "缺少风险日期")
    tape.days = days[t]
    tape.market = tape.market[:, t]
    tape.status = tape.status[:, t]
    tape.levels = tape.levels[:, t]
    tape.picks = tape.picks[:, :, :, t]
    details = []
    for key, value in items.items():
        config = cc.fill(book, value)
        methods = cs.plans(tape, config)
        for stage, (p, s) in enumerate(methods, 1):
            for i, j in zip(*np.where(s >= limit[p])):
                details.append(
                    dict(
                        key=key,
                        stage=stage,
                        expert=int(i),
                        day=tape.days[j],
                        code=codes[p[i, j]],
                        exit=days[s[i, j]],
                        rule=config.sell.iat[i],
                    )
                )
    hits = pd.DataFrame(
        details, columns=["key", "stage", "expert", "day", "code", "exit", "rule"]
    )
    records = labels.merge(hits, on="key")
    table(DIR / "variants.csv", records)
    return dict(
        events=len(risk),
        days=len(t),
        catalogs=len(items),
        hits=len(hits),
        affected=hits.key.nunique(),
    )


def main():
    init()
    days, codes, limit = risk_dates()
    data = rl.raw(True)
    require(
        np.array_equal(days, data.days) and np.array_equal(codes, data.codes),
        "历史缓存日历不一致",
    )
    baseline = [reaches(p, s, limit) for p, s in data.view[3]]
    joint = ji.load(True)
    require(
        np.array_equal(days, joint.days) and np.array_equal(codes, joint.codes),
        "窗口试验日历不同",
    )
    windows = reaches(joint.picks, joint.sold, limit)
    check = catalog(days, codes, limit)
    print(baseline, windows, check, flush=True)
    dump(
        DIR / "audit.json",
        dict(
            baseline=baseline,
            windows=windows,
            **check,
            source=digest(__file__),
            files={"variants.csv": digest(DIR / "variants.csv")},
        ),
    )
    require(not any(baseline) and not windows, "原型或窗口比较需重算")


if __name__ == "__main__":
    main()
