"""在分型入围者之间穷举两种交易规则、市场状态和方向。切换只作用于新订单。"""

import json
import numpy as np
import pandas as pd
from numba import njit, set_num_threads

from .account import summaries
from .common import OUT, folder, load, dump
from .rules import CAPS
from .select import config, description, regimes, metric
from .replay import Replay, stats, verify_single


@njit(cache=True)
def combine(state, entries, which, exits, sold, book, end):
    q, r = len(state), len(entries)
    out = np.empty((q, r, r, 5))
    for pair in range(q * r):
        k, i = divmod(pair, r)
        for j in range(r):
            free = 0
            eq = peak = 1.0
            dd = n = w = left = 0.0
            for t in range(end - 1):
                if t < free or eq <= 0.0:
                    continue
                a = i if state[k, t] else j
                e = entries[a, t]
                if e < 0:
                    continue
                free = sold[e, exits[a]]
                value, high, low, local = book[e, which[a]]
                dd = max(dd, local, 1.0 - eq * low / peak)
                peak = max(peak, eq * high)
                eq *= value
                if free < end:
                    n += 1
                    w += int(value > 1.0)
                    left += int(state[k, t])
            out[k, i, j, 0] = eq
            out[k, i, j, 1] = dd
            out[k, i, j, 2] = n
            out[k, i, j, 3] = w
            out[k, i, j, 4] = left
    return out


def solve(post):
    sets = ["frozen"] + (["oracle"] if post else [])
    table = pd.concat(
        [pd.read_csv(OUT / (k + "_families.csv")) for k in sets], ignore_index=True
    )
    # 一种形态 × 一种群条件 × 一种选参口径各一名。无群基线不参与混合。
    choices = sorted({tuple(config(r)) for _, r in table[table.group > 0].iterrows()})
    tag = "recent"
    data = pd.read_csv(folder(tag) / "market.csv")
    end = len(data) if post else int(np.sum(data.day <= 20241231))
    pred = regimes(data.iloc[:end])
    et, ej, gap, sold, events, gates = [
        load(tag, k)
        for k in ("event_t", "event_j", "entry_gap", "sold", "events", "gates")
    ]
    exits = np.array([v[-1] for v in choices])
    distinct, which = np.unique(exits, return_inverse=True)
    book = summaries(
        et,
        ej,
        gap,
        sold[:, distinct].copy(),
        load(tag, "opening"),
        load(tag, "mark"),
        end,
    )
    entries = []
    for r, m, c, s in choices:
        line = events[r, : end - 1]
        entries.append(
            np.where(
                (line >= 0) & gates[m, : end - 1] & (gap[line] < CAPS[c]), line, -1
            )
        )
    result = combine(
        np.stack(list(pred.values())), np.stack(entries), which, exits, sold, book, end
    )
    eq, dd, n, w, left = np.moveaxis(result, -1, 0)
    score = metric(eq, dd, n, w)
    valid = (
        (n >= (25 if post else 15))
        & (left >= 5)
        & (n - left >= 5)
        & ~np.eye(len(choices), dtype=bool)
    )
    q, i, j = np.unravel_index(np.argmax(np.where(valid, score, -np.inf)), score.shape)
    model = dict(switch=list(pred)[q], yes=list(choices[i]), no=list(choices[j]))
    name = "post_wide" if post else "wide"
    data = dict(
        model=model,
        cutoff=int(data.day.iloc[end - 1]),
        branches=len(choices),
        combinations=int(len(pred) * len(choices) * (len(choices) - 1)),
        valid=int(valid.sum()),
        within_sample_score=float(score[q, i, j]),
        yes=description(model["yes"]),
        no=description(model["no"]),
    )
    f = OUT / (name + ".json")
    if f.exists() and json.loads(f.read_text(encoding="utf8")) != data:
        raise RuntimeError("不同版本需要独立目录")
    dump(f, data)
    sim = Replay(tag)
    d, _ = sim.run(model, until=str(data["cutoff"]))
    verify_single(stats(d), result[q, i, j, :4])
    print(name, data["combinations"], model, stats(d), flush=True)


if __name__ == "__main__":
    set_num_threads(10)
    solve(False)
    solve(True)
