"""只在截至 2023 年的行情上筛选分阶段退出条件。"""

import json
import numpy as np
from .config import HERE, OUT, CUT, STARTS, canonical, filehash, write
from .partial import PIN, CONDITIONS, choices, batch, family, samples

STAGES = STARTS[:3]
MODES = (0, 1, 5)
REFERENCE = {
    "v4": (0, 0, 0, 0),
    "first": (0, 1, 0, 50),
    "half_peer": (3, 1, 0, 50),
    "weak_both": (4, 1, 0, 50),
    "full_peer": (3, 1, 0, 100),
    "negative": (1, 1, 0, 50),
    "breadth": (2, 1, 0, 50),
    "trim_lag": (7, 1, 0, 50),
    "trim_lag2": (8, 1, 0, 50),
    "trail3": (CONDITIONS.index("draw3"), 1, 0, 50),
    "gain5": (CONDITIONS.index("profit5"), 1, 0, 50),
    "loss3": (CONDITIONS.index("below3"), 1, 0, 50),
}


def assess(data, rules, starts=STAGES, modes=MODES):
    x, p, f, m = data
    return batch(
        x.days, x.bars, p, f, m, x.days.searchsorted(starts), rules, np.array(modes)
    )


def rank():
    data = samples(until=CUT)
    assert data[0].days[-1] < CUT and data[0].bars.sessions[-1] < CUT
    rules = choices()
    y = assess(data, rules)
    score = y[:, :, :, 4] - y[0, :, :, 4]
    value = score.mean(axis=(1, 2)) - 0.5 * score.std(axis=(1, 2))
    valid = (
        (score[:, :2, :2] >= -1e-10).all(axis=(1, 2))
        & (y[:, :, 0, 2] >= 0.8 * y[0, :, 0, 2]).all(axis=1)
        & (y[:, :, 0, 5] >= np.array([5, 3, 2])).all(axis=1)
        & (value > 1.0e-10)
    )
    groups = np.array([family(r) for r in rules])
    chosen = {}
    for name in ("peer", "stock", "market", "overall"):
        for percent, mask in (("part", rules[:, 3] < 100), ("all", rules[:, 3] == 100)):
            ok = valid & mask & ((groups == name) if name != "overall" else True)
            chosen[name + "_" + percent] = (
                int(np.where(ok, value, -np.inf).argmax()) if ok.any() else 0
            )
    return rules, y, value, valid, chosen


def fit():
    rules, y, value, valid, chosen = rank()
    rows = []
    for i, r in enumerate(rules):
        a = y[i, 0, 0]
        rows.append(
            dict(
                no=i,
                family=family(r),
                condition=CONDITIONS[r[0]],
                age=r[1],
                branch=r[2],
                fraction=r[3],
                value=value[i],
                eligible=valid[i],
                gain=a[0] - 1,
                dd=a[1],
                n=a[2],
                w=a[3],
                trigger=a[5],
                trim=a[6],
            )
        )
    write("partial_development", rows)
    obj = {
        "plan": PIN,
        "program": {f: filehash(HERE / f) for f in ("partial.py", "partial_fit.py")},
        "before": CUT,
        "tested": len(rules),
        "eligible": int(valid.sum()),
        "chosen": chosen,
        "winners": {k: rules[v].tolist() for k, v in chosen.items()},
        "summary": {k: y[i].tolist() for k, i in chosen.items()},
    }
    path = OUT / "partial_choice.json"
    if path.exists() and json.loads(path.read_text(encoding="utf8")) != obj:
        raise ValueError("不同结果请在临时目录复算")
    path.write_text(canonical(obj), encoding="utf8")
    print(filehash(path), len(rules), valid.sum())
    print({k: (CONDITIONS[v[0]], v[1:]) for k, v in obj["winners"].items()})


if __name__ == "__main__":
    fit()
