"""核验开发选择后查看较晚行情。开发赢家、人工指定与事后诊断区分保留。"""

from __future__ import annotations
import json
from copy import copy
from itertools import product
import numpy as np

from .config import filehash, HERE, OUT, write, STARTS, CUT, DIRECT
from .range_fit import (
    PIN,
    TRAIN,
    TYPES,
    FIXED,
    choose,
    action,
    conditions,
    research,
    grid,
    run_grid,
    KEYS,
)
from .feedback import plans, MODES
from .balance import MAIN, ROUTES, exhaustive
from .guarded import History, BASE
from .evaluate import intervals
from .exposure import stats

DIGEST = "37bc8699a0e7234c66bf53932653c91f7970df90e455d828c213e6b70bfa1a2a"


def selected(verify=False):
    path = OUT / "range_choice.json"
    assert filehash(path) == DIGEST
    obj = json.loads(path.read_bytes())
    assert (
        obj["last"] < CUT
        and obj["script"] == filehash(HERE / "range_fit.py")
        and obj["plan"] == PIN
    )
    if verify:
        a = research(CUT)
        choices, y, rank, valid, idx = choose(a)
        assert idx == obj["ids"] and int(valid.sum()) == obj["eligible"]
        for key, i in idx.items():
            assert choices[i].tolist() == obj["rules"][key]
            np.testing.assert_allclose(
                obj["results"][key], y[i], atol=1.0e-11, rtol=1.0e-11
            )
    return {
        **FIXED,
        **{
            "dev_" + k: tuple(v)
            for k, v in obj["rules"].items()
            if any(v) or k in ("best", "repeat")
        },
    }


def variant(a, row, key):
    h = copy(a)
    h.p = action(a.p, *key, np.asarray(row))
    assert (h.p[:, 1] <= 0).all() and (h.p[:, 2] >= 2).all() and (h.p[:, 3] >= 0).all()
    return h


def validate(a, choices, key):
    # 用完整研究载入器重算截止日期以前的记录，每个入围动作都应逐项对应。
    original = json.loads((OUT / "range_choice.json").read_bytes())
    for name, row in choices.items():
        if not name.startswith("dev_"):
            continue
        b = variant(a, row, key)
        for j, s in enumerate(TRAIN):
            for k, mode in enumerate(("matched", "open", "miss")):
                assert TYPES[k] in (0, 1, 5)
                f = b.frame(s, BASE, mode, stop=CUT)
                info = stats(f)
                baseline = original["results"][name[4:]][j][k]
                got = [
                    info["gain"] + 1,
                    info["dd"],
                    info["n"],
                    info["w"],
                    info["score"],
                ]
                np.testing.assert_allclose(got, baseline[:5], atol=1e-10, rtol=1e-10)


def posthoc(a, early):
    candidates = grid()
    starts = STARTS[-1:] if early else STARTS[:-1]
    z = run_grid(a, candidates, starts)
    relative = z[..., 0] / z[:1, ..., 0] - 1
    score = z[..., 4] - z[:1, ..., 4]
    dd = z[..., 1] - z[:1, ..., 1]
    positive = (relative > 1e-8) & (score > 1e-8)
    return [
        dict(
            early=early,
            no=i,
            condition=KEYS[r[0]],
            bid=r[1],
            hold=r[2],
            trail=r[3],
            skip=r[4],
            up=positive[i].sum(),
            cases=positive[i].size,
            worst=relative[i].min(),
            worst_score=score[i].min(),
            max_dd=dd[i].max(),
            mean_score=score[i].mean(),
            main_relative=relative[i, 0 if early else 1, 0],
            tail=relative[i, -1, 0],
        )
        for i, r in enumerate(candidates)
    ]


def check():
    chosen = selected(True)
    rows, annual, transactions, wide, near = [], [], [], [], []
    for early in (False, True):
        a = History(early)
        weights, _ = plans(a)
        state = conditions(a)
        starts = STARTS[-1:] if early else STARTS[:-1]
        if not early:
            validate(a, chosen, state)
        wide += posthoc(a, early)
        for n, v in product((7, 10, 12, 14, 16, 20, 25), (3.5, 4.0, 4.5)):
            gate = conditions(a, n, v)
            for name, row in chosen.items():
                if name == "plain" or row[0] in (0, 7, 8, 9, 10):
                    continue
                h = variant(a, row, gate)
                for s in starts:
                    r = h.run(s, BASE)
                    near.append(
                        dict(
                            name=name,
                            start=s,
                            window=n,
                            anchor=v,
                            gain=r[-1, 0] - 1,
                            dd=r[:, 2].max(),
                            n=r[:, 3].sum(),
                            w=r[:, 4].sum(),
                        )
                    )
        for name, row in chosen.items():
            h = variant(a, row, state)
            extra = name in (
                "plain",
                "dev_best",
                "dev_low",
                "dev_very_high",
                "dev_leader_high",
            )
            for route in ROUTES if extra else ("v4",):
                for alloc in (
                    ("plain", "active", "d20", "d20half") if extra else ("plain",)
                ):
                    expanded = alloc == "plain" and route == "v4"
                    for s in starts:
                        for mode in (
                            MODES if expanded else ("matched", "miss", "direct", "late")
                        ):
                            detail = mode == "matched" and s in (MAIN, DIRECT)
                            f, t, x = exhaustive(
                                h, weights[alloc], route, s, mode, detail
                            )
                            rec = dict(
                                name=name,
                                path=route,
                                allocation=alloc,
                                start=s,
                                mode=mode,
                            )
                            if detail and expanded:
                                annual.extend(dict(**rec, **r) for r in intervals(f))
                                transactions.extend(dict(**rec, **r) for r in t)
                            rows.append(dict(**rec, **stats(f), **x))
    write("range_year", annual)
    write("range_trades", transactions)
    write("range_neighborhood", near)
    full = write("range_post", wide)
    u = write("range", rows)
    print(full.groupby("early")[["up", "cases", "worst"]].max())
    v = u[
        (u.start == MAIN)
        & (u.path == "v4")
        & (u.allocation == "plain")
        & (u["mode"] == "matched")
    ]
    print(
        v[["name", "gain", "dd", "worst_dd", "n", "w"]].round(4).to_string(index=False)
    )


if __name__ == "__main__":
    check()
