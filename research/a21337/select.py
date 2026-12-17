"""分段冻结候选，验证段未参与选择。全样本最高值另存为事后上界。"""

import argparse
import hashlib
import json
import numpy as np
import pandas as pd

from .common import OUT, folder, load, dump
from .rules import EXITS, NRULE, CAPS, STYLES, GROUPS, TRIGGERS, describe

BASE = 16
BLOCK = 24


def metric(eq, dd, n, w):
    return (
        np.log2(np.maximum(eq, 1.0e-20)) + 10.0 * (w - 0.5 * n) / (n + 20.0) - 10.0 * dd
    )


def scores(result, minimum, smooth=True):
    eq, dd, n, w = np.moveaxis(result, -1, 0)
    raw = metric(eq, dd, n, w)
    # 开盘上限与持有期近邻平滑。单日持有按原值，移动止盈只在同类内平滑。
    if smooth:
        other = raw.copy()
        for start, end, holds in [(1, 226, 5), (226, 244, 3)]:
            block = other[..., start:end].reshape((*raw.shape[:-1], holds, -1))
            block[...] = block.mean(axis=-2, keepdims=True)
        raw = 0.5 * raw + 0.25 * raw.mean(axis=2, keepdims=True) + 0.25 * other
    return np.where((n >= minimum) & (eq > 0) & np.isfinite(raw), raw, -np.inf)


def record(pool, label, values, r0, g0, group, style, mask=None):
    if mask is not None:
        values = np.where(mask, values, -np.inf)
    ix = np.unravel_index(np.argmax(values), values.shape)
    val = float(values[ix])
    if not np.isfinite(val):
        return
    key = (label, style, group)
    item = (val, [int(ix[0] + r0), int(ix[1] + g0), int(ix[2]), int(ix[3])])
    if key not in pool or val > pool[key][0]:
        pool[key] = item


def candidates(post=False):
    chosen = {}
    if post:
        full = load("recent", "full")
    else:
        early, train = load("past", "early"), load("recent", "train")
    no_peer = np.array([row[3] not in (1, 3) for row in EXITS])
    for i in range(0, NRULE, BLOCK):
        s = slice(i, i + BLOCK)
        f = i // (NRULE // len(STYLES))
        if post:
            sets = [
                ("all", scores(full[s], 1, False), 0),
                ("all_stable", scores(full[s], 25), 0),
            ]
        else:
            a = scores(early[s], 25)
            b = scores(train[s], 15)
            # 两段都需足够成交，较弱的一段占 75%。
            joint = 0.75 * np.minimum(a, b[:, :BASE]) + 0.25 * np.maximum(
                a, b[:, :BASE]
            )
            sets = [("pre", a, 0), ("joint", joint, 0), ("sent", b[:, BASE:], BASE)]
        for key, val, offset in sets:
            for g in range(len(GROUPS)):
                record(
                    chosen,
                    key,
                    val[4 * g : 4 * g + 4],
                    i + 4 * g,
                    offset,
                    g,
                    f,
                    no_peer if g == 0 else None,
                )
        if (i + BLOCK) % (NRULE // len(STYLES)) == 0:
            print("fit", STYLES[f], flush=True)
    rows = []
    for (name, f, g), (value, config) in chosen.items():
        rows.append(
            dict(
                sample=name,
                family=f,
                group=g,
                objective=value,
                rule=config[0],
                market=config[1],
                cap=config[2],
                exit=config[3],
            )
        )
    table = pd.DataFrame(rows).sort_values(
        ["sample", "objective"], ascending=[True, False], kind="stable"
    )
    return table


def config(row):
    return [int(row[k]) for k in ("rule", "market", "cap", "exit")]


def description(spec):
    r, m, c, s = spec
    space = json.loads((OUT / "space.json").read_text(encoding="utf-8"))
    h, tp, sl, tr, trailing = EXITS[s]
    return dict(
        **describe(r),
        market=space["gates"][m],
        gap=CAPS[c],
        hold=h,
        take=tp,
        stop=sl,
        trigger=TRIGGERS[tr],
        trail=trailing,
    )


def regimes(frame):
    a = frame.advance.to_numpy()
    b = frame.above20.to_numpy()
    m = frame.e_ma20.to_numpy()
    return {
        "上涨占比≥40%": a >= 0.4,
        "上涨占比≥50%": a >= 0.5,
        "上涨占比≥60%": a >= 0.6,
        "站上20日线≥40%": b >= 0.4,
        "站上20日线≥50%": b >= 0.5,
        "站上20日线≥60%": b >= 0.6,
        "等权指数站上20日线": m >= 0,
        "大盘成交比≥1.1": frame.market_vol.to_numpy() >= 1.1,
        "等权近5日非负": frame.e5.to_numpy() >= 0,
    }


def routing(tag, model):
    m = pd.read_csv(folder(tag) / "market.csv")
    side = regimes(m)[model["switch"]] if "switch" in model else np.ones(len(m), bool)
    return np.where(side[:, None], model["yes"], model.get("no", model["yes"]))


def switch_search(table, post):
    """只在训练区间评估切换方案。每条路径按单仓连续回放，分支不单独叠加。"""
    from .account import summaries

    tag = "recent"
    market = pd.read_csv(folder(tag) / "market.csv")
    end = len(market) if post else int(np.sum(market.day <= 20241231))
    et, ej, gap, sold = [
        load(tag, x) for x in ("event_t", "event_j", "entry_gap", "sold")
    ]
    events, gates = load(tag, "events"), load(tag, "gates")
    names = ["all", "all_stable"] if post else ["joint", "sent"]
    pool = (
        table[(table.group > 0) & table["sample"].isin(names)]
        .groupby(["sample", "family"], sort=False)
        .head(1)
    )
    choices = [config(row) for _, row in pool.iterrows()]
    exits, rev = np.unique([q[3] for q in choices], return_inverse=True)
    book = summaries(
        et, ej, gap, sold[:, exits].copy(), load(tag, "opening"), load(tag, "mark"), end
    )
    active = []
    for r, m, c, s in choices:
        line = events[r, : end - 1]
        active.append(
            np.where(
                (line >= 0) & gates[m, : end - 1] & (gap[line] < CAPS[c]), line, -1
            )
        )
    winner = None
    count = 0
    for name, side in regimes(market.iloc[: end - 1]).items():
        for i, first in enumerate(choices):
            for j, second in enumerate(choices):
                if i == j or first == second:
                    continue
                count += 1
                ev = np.where(side, active[i], active[j])
                free = 0
                eq, peak, dd, n, w, leg = 1.0, 1.0, 0.0, 0, 0, 0
                for t in np.flatnonzero(ev >= 0):
                    if t < free or eq <= 0.0:
                        continue
                    e = ev[t]
                    idx = i if side[t] else j
                    free = sold[e, choices[idx][3]]
                    value, high, low, md = book[e, rev[idx]]
                    dd = max(dd, md, 1.0 - eq * low / peak)
                    peak = max(peak, eq * high)
                    eq *= value
                    if free < end:
                        n += 1
                        w += int(value > 1.0)
                        leg += int(side[t])
                if min(leg, n - leg) < 5 or n < (25 if post else 15):
                    continue
                score = metric(eq, dd, n, w)
                if winner is None or score > winner[0]:
                    winner = (score, dict(switch=name, yes=first, no=second))
    assert winner is not None
    print(
        "switches",
        count,
        "cutoff",
        market.day.iloc[end - 1],
        "score",
        round(winner[0], 3),
        flush=True,
    )
    return winner[1], count


def freeze(post=False):
    key = "oracle" if post else "frozen"
    if post and not (OUT / "frozen.json").is_file():
        raise RuntimeError("先封存训练选择")
    table = candidates(post)
    table.to_csv(OUT / (key + "_families.csv"), index=False)
    models = {}
    for name, g in table.groupby("sample"):
        for mask, suffix in [(g.group > 0, ""), (g.group == 0, "_control")]:
            models[name + suffix] = dict(yes=config(g[mask].iloc[0]))
    models["mix"], count = switch_search(table, post)
    if post:
        models = {"post_" + k: v for k, v in models.items()}
    file = OUT / (key + ".json")
    obj = dict(
        cutoff="20261204" if post else "20241231",
        candidate_pairs=count,
        models=models,
        descriptions={
            k: {a: description(b) if a != "switch" else b for a, b in v.items()}
            for k, v in models.items()
        },
    )
    if file.exists() and json.loads(file.read_text(encoding="utf8")) != obj:
        raise RuntimeError("封存文件已有不同选择，请使用独立实验目录")
    dump(file, obj)
    print(key, hashlib.sha256(file.read_bytes()).hexdigest(), flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--post", action="store_true")
    freeze(cli.parse_args().post)
