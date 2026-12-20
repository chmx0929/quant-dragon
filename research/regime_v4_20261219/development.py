"""仅使用 2017–2023 的两套估价和多起点，输出开发记录。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import json
import time
from .inputs import CUTOFF, load
from .panel import CACHE
from .engine import grid
from .policies import Book, singles, substitutions, secondary, sector

RANGES = (
    (2017, 2023),
    (2020, 2023),
    (2017, 2019),
    (2020, 2021),
    (2022, 2023),
    (2019, 2023),
)
DEV_MODES = (0, 1)


def js(s):
    return json.dumps(s, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def samples(x, windows):
    starts = x.days.searchsorted(
        np.asarray([start * 10000 + 101 for start, _ in windows])
    )
    ends = x.days.searchsorted(
        np.asarray([(end + 1) * 10000 + 101 for _, end in windows])
    )
    assert (ends > starts).all() and x.days[-1] < CUTOFF
    return starts, ends


def develop(start=20170101, stop=CUTOFF):
    assert stop <= CUTOFF
    x = load().section(start, stop)
    return Book(x)


def evaluate(book, choices, windows=RANGES, modes=DEV_MODES, chunk=512, quiet=False):
    x = book.x
    st, ed = samples(x, windows)
    costs = np.empty((len(choices), len(st), len(modes), 8))
    start = time.perf_counter()
    for i in range(0, len(choices), chunk):
        specs = choices[i : i + chunk]
        a = np.empty((len(specs), book.n, 11))
        for j, s in enumerate(specs):
            a[j] = book.plan(s)
        value = grid(x.days, x.bars, a, st, ed, np.array(modes))
        assert np.isfinite(value).all() and (value[:, :, :, 0] > 0).all(), i
        costs[i : i + len(a)] = value
        if not quiet and (i % (chunk * 20) == 0 or i + chunk >= len(choices)):
            print(
                "完成",
                min(len(choices), i + chunk),
                "/",
                len(choices),
                round(time.perf_counter() - start, 1),
                "秒",
                flush=True,
            )
    return costs, ed - st


def score(stats, length):
    returns, drawdowns, n, w = [stats[..., k] for k in range(4)]
    ann = np.log(returns) * 242 / np.asarray(length)[None, :, None]
    return ann + 0.65 * ((w + 5) / (n + 10) - 0.5) - 0.8 * drawdowns


def classify(s):
    if not s:
        return "base", "base"
    if "switch" in s:
        return "annual", "annual"
    if len(s.get("rules", [])) > 1:
        return "combo", "combo"
    if "pool" in s:
        return "market", next(iter(s["pool"]))
    rule = s["rules"][0]
    state = rule.get("if")
    if not state:
        return "fixed", rule["op"]
    if rule["op"] == "secondary":
        return "extra", str(rule["val"])
    if isinstance(state, dict):
        return "vote", rule["op"]
    return sector(state[0]), rule["op"]


def summarize(specs, stats, length):
    assert specs[0] == {}
    raw = score(stats, length)
    diff = raw - raw[:1]
    periods = diff[:, 2:5, :].mean(axis=2)
    full = diff[:, 0, :]
    diffmin = full.min(axis=1)
    calc = (
        0.26 * full.mean(axis=1)
        + 0.18 * diffmin
        + 0.2 * diff[:, 1, :].mean(axis=1)
        + 0.19 * np.median(periods, axis=1)
        + 0.10 * periods.min(axis=1)
        + 0.07 * diff[:, 5, :].mean(axis=1)
    )
    kind, op = zip(*map(classify, specs))
    res = pd.DataFrame(
        dict(
            i=np.arange(len(specs)),
            family=kind,
            op=op,
            dev=calc,
            main=full[:, 0],
            strict=full[:, 1],
            p17=periods[:, 0],
            p20=periods[:, 1],
            p22=periods[:, 2],
        )
    )
    for idx, lab in enumerate(("", "d")):
        vals = stats[:, 0, idx, :]
        for k, col in enumerate(
            ("nav", "dd", "n", "w", "orders", "buy", "held", "small")
        ):
            res[lab + col] = vals[:, k]
        res[lab + "win"] = vals[:, 3] / np.maximum(1, vals[:, 2])
    # 保留样本且独立两套账均有增益。后续邻域分析继续看不过线的候选。
    res["eligible"] = (
        (res.n >= 0.65 * res.n.iloc[0])
        & (res.dn >= 0.65 * res.dn.iloc[0])
        & (diffmin > 0)
    )
    res["positive"] = (periods > 0).sum(axis=1)
    res["robust"] = res.dev
    return res


def neighborhood(result, specs):
    labels = []
    for i, s in enumerate(specs):
        if len(s.get("rules", [])) > 1:
            labels.append(str(i))
            continue
        conditions = s.get("rules", [{}])[0].get("if")
        if not isinstance(conditions, list):
            labels.append(str(i))
            continue
        rule = s["rules"][0]
        labels.append(
            js(
                [
                    conditions[0],
                    conditions[2],
                    rule["op"],
                    rule.get("side"),
                    rule.get("val"),
                ]
            )
        )
    groups = result.groupby(labels, sort=False).dev
    avg = groups.transform(lambda a: a.rolling(3, min_periods=2, center=True).mean())
    low = groups.transform(lambda a: a.rolling(3, min_periods=2, center=True).min())
    result["robust"] = (
        0.4 * result.dev + 0.4 * avg.fillna(result.dev) + 0.2 * low.fillna(result.dev)
    )
    return result


def save_screen(tag, specs, stats, length):
    CACHE.mkdir(parents=True, exist_ok=True)
    np.savez(CACHE / f"{tag}.npz", stats=stats, length=length)
    (CACHE / f"{tag}.json").write_text(js(specs), encoding="utf-8")
    df = neighborhood(summarize(specs, stats, length), specs)
    df.to_csv(CACHE / f"{tag}.csv", index=False)
    return df


def read_screen(tag="screen"):
    d = pd.read_csv(CACHE / f"{tag}.csv")
    specs = json.loads((CACHE / f"{tag}.json").read_bytes())
    return d, specs


def screen():
    b = develop()
    specs = [{}, *substitutions(), *secondary(), *singles(b)]
    print(len(specs), "plans", b.x.days[[0, -1]], flush=True)
    stats, lenx = evaluate(b, specs)
    d = save_screen("screen", specs, stats, lenx)
    df = d[(d.eligible) & (d.positive >= 2)].sort_values("robust", ascending=False)
    print(
        df.groupby("family", sort=False)
        .head(1)[["family", "op", "dev", "robust", "n", "nav", "dd", "dnav", "ddd"]]
        .round(3)
        .to_string(index=False)
    )
    print("达标", len(df), "基准", d.nav.iat[0])


if __name__ == "__main__":
    screen()
