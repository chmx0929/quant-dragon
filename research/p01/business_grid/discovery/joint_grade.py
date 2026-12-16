"""分解为模板内的历史观察账户。窗口决定形态，市场门决定哪些日期可以参与。"""

import argparse
from hashlib import sha256
import json
from time import perf_counter
from types import SimpleNamespace
import numpy as np
import pandas as pd

from . import (
    ballot_pool as bp,
    bank,
    catalog_speed as speed,
    compact_grid as cg,
    joint_input as ji,
    market_grid as mg,
    nested,
    regime as rg,
    relearn as rl,
    roster,
    smooth,
)
from .common import init, digest, dump, table
from ..settings import require

DIR = ji.DIR / "grades"
WIDTHS = ji.WIDTHS
LABELS = ("standard480", "positive480", "negative480", "standard240", "negative240")
PROFILES = ("b_r1104", "b_r1140", "b_r23400", "b_s510", "s510", "r23400")


def prepare(early):
    src = cg.reduced(rl.raw(early))
    data = ji.load(early)
    require(
        np.array_equal(src.days, data.days)
        and np.array_equal(src.codes, data.codes)
        and src.book.equals(data.rules.drop(columns="index")),
        "时间、股票或策略不匹配",
    )
    loc = src.view[1].index("涨跌停比至少二")
    return SimpleNamespace(
        data=data,
        days=data.days,
        pricing=src.view[-2:],
        positions=src.view[3],
        book=src.book,
        hot=src.view[2][:, loc],
        bull=src.view[2][:, 0],
        early=early,
    )


def markets(series):
    grid = {}
    conditions = []
    for kind, hot, n, delay, mask in mg.masks(
        series.score.to_numpy(), series["count"].to_numpy()
    ):
        key = sha256(mask.tobytes()).hexdigest()[:20]
        if key in grid:
            require(np.array_equal(grid[key], mask), "门槛哈希冲突")
        grid[key] = mask
        conditions.append(dict(study=kind, hot=hot, limit=n, delay=delay, key=key))
    require(len(conditions) == 245, "市场门缺失")
    info = pd.DataFrame(conditions)
    info["distance"] = np.where(
        info.study.eq("grid") | info.study.eq("base"),
        np.abs(info.hot - 50) + np.abs(info.limit - 80),
        1000,
    )
    info = info.sort_values("distance", kind="stable", ignore_index=True)
    return info, {x: grid[x] for x in pd.unique(info.key)}


def calendar(left, right):
    base = bp.read(rl.DIR / "control")
    days = np.r_[left.days, right.days]
    cut = base["update"].to_numpy()
    observations = base.through.fillna(base["update"]).to_numpy()
    index = days.searchsorted(observations)
    require(
        np.array_equal(days[index], observations) and np.all(observations <= cut),
        "行情被提前使用",
    )
    require(
        np.array_equal(
            cut,
            np.r_[
                left.days[rl.ct.slices(left.days, "每月", 0)],
                right.days[rl.ct.slices(right.days, "每月", len(left.days))],
            ],
        ),
        "月份不符",
    )
    return cut, index + 1


def observation(section, condition, risk):
    step = section.data
    stocks = step.picks[:, risk].reshape(-1, len(section.days))
    sold = step.sold[:, risk].reshape(stocks.shape)
    routes = np.where(condition, np.arange(len(stocks), dtype=np.int32)[:, None], -1)
    return bank.exposures(routes, stocks, sold, *section.pricing, 0, len(section.days))


def learn(left, right, mask, ends, mode):
    first = len(left.days)
    if mode == 0:
        signal = mask
        widths = np.array([480, 240])
    elif mode in (1, 2):
        signal = mask & (np.r_[left.hot, right.hot] == (mode == 1))
        widths = np.array([480])
    else:
        signal = mask & ~np.r_[left.bull, right.bull]
        widths = np.array([240])
    raw = []
    for risk in range(3):
        a = observation(left, signal[:first], risk)
        b = observation(right, signal[first:], risk)
        merged = smooth.stitching([a], [b])[0]
        del a, b
        if mode == 0 and risk == 1:
            enabled = roster.observer(merged[1], merged[2], 7, 4, 1)
        z = speed.summaries(*merged, ends, widths)
        del merged
        raw.append(np.stack((speed.grade(z), z[..., 0]), axis=-1))
    scores, count = rg.comparison(
        np.stack(raw, axis=2).reshape(-1, len(raw), z.shape[-2], 2), "均值"
    )
    scores = scores.reshape(len(widths), len(ends), -1)
    count = count.reshape(scores.shape)
    if mode == 0:
        return scores, enabled.reshape(len(WIDTHS), len(left.book), -1)
    return scores[0], count[0]


def grade(left, right, mask, ends):
    normal, gate = learn(left, right, mask, ends, 0)
    g = [normal[0]]
    for category in (1, 2):
        sub, n = learn(left, right, mask, ends, category)
        g.append(rg.adjust(normal[0], sub, n, 20.0))
    g.append(normal[1])
    sub, n = learn(left, right, mask, ends, 3)
    g.append(rg.adjust(normal[1], sub, n, 0.0))
    raw = np.stack(g).reshape(len(g), len(ends), len(WIDTHS), -1).transpose(2, 0, 1, 3)
    dims = raw.shape
    shrunk = speed.regular(
        raw.reshape(-1, dims[-1]), left.book.template.to_numpy()
    ).reshape(dims)
    return shrunk, gate


def direct(grades, gates, section, updates, width3, width6):
    # 此处直接在全部 144 条内排名，作为分解算法的独立检查。
    types = pd.factorize(section.book.setup)[0]
    points = np.where(
        section.book.template.eq(3), WIDTHS.index(width3), WIDTHS.index(width6)
    )
    data = grades.transpose(0, 3, 1, 2)[points, np.arange(len(points))].transpose(
        1, 2, 0
    )
    flags = gates[points, np.arange(len(points))]
    at = updates.searchsorted(section.days, "right") - 1
    order = np.stack([rg.top(v, types, 0.0, np.arange(len(v)), len(v)) for v in data])
    t = np.arange(len(section.days))
    out = np.empty((4, len(PROFILES), len(t)), np.int16)
    for h in range(4):
        stationary = order[0, h % 2, at]
        strong = order[np.where(section.hot, 1, 2), h % 2, at]
        weak = order[np.where(section.bull, 3, 4), h % 2, at]
        if h < 2:
            actions = [weak, np.where(section.bull, -1, weak), strong, stationary]
        else:
            actions = [strong] * 4
        all_actions = np.stack([*actions, stationary, strong])
        out[h] = np.where(
            (at >= 0) & (all_actions >= 0) & flags[all_actions, t], all_actions, -1
        )
    return out


def verify(left, right, q, gates, updates, full=False):
    pairs = (
        [(10, 10)]
        if not full
        else [
            (a, b)
            for a, b in [(10, 10), (9, 10), (10, 11), (9, 11), (11, 9), (8, 12)]
            if (cg.DIR / "width" / f"{a}_{b}" / "audit.json").is_file()
        ]
    )
    for section, stage, sl in zip(
        (left, right),
        rl.STAGES,
        (slice(0, len(left.days)), slice(len(left.days), None)),
        strict=True,
    ):
        for a, b in pairs:
            current = direct(q, gates[:, :, sl], section, updates, a, b)
            target = cg.DIR / "width" / f"{a}_{b}"
            with np.load(nested.read(target, stage + ".npz")) as f:
                expected = f["tensor"][:, [rl.PROFILES.index(m) for m in PROFILES]]
            where = np.argwhere(current != expected)
            require(
                not len(where),
                "月度账户分解不符 " + str((stage, a, b, len(where), where[:2])),
            )
    return len(pairs)


def run(limit):
    tic = perf_counter()
    left, right = prepare(True), prepare(False)
    info, grid = markets(
        pd.concat([left.data.report, right.data.report], ignore_index=True)
    )
    updates, ends = calendar(left, right)
    table(DIR / "conditions.csv", info)
    results = []
    for i, (key, mask) in enumerate(grid.items()):
        if limit and i >= limit:
            return
        folder = DIR / key
        file = folder / "signals.npz"
        if (folder / "audit.json").is_file():
            value = json.loads((folder / "audit.json").read_bytes())
            require(value["source"] == digest(__file__), "代码已经变化")
            nested.read(folder, "signals.npz")
        else:
            values, gates = grade(left, right, mask, ends)
            checks = verify(left, right, values, gates, updates, True) if i == 0 else 0
            folder.mkdir(parents=True, exist_ok=True)
            np.savez_compressed(
                file,
                grade=values,
                enabled=np.packbits(gates, axis=2),
                updates=updates.astype(str),
                ends=ends,
                market=mask,
                widths=WIDTHS,
            )
            value = dict(
                key=key,
                checks=checks,
                files={"signals.npz": digest(file)},
                source=digest(__file__),
            )
            dump(folder / "audit.json", value)
        results.append(
            dict(key=key, sha=value["files"]["signals.npz"], cases=value["checks"])
        )
        print(
            i + 1,
            len(grid),
            key,
            value["checks"],
            round(perf_counter() - tic, 2),
            flush=True,
        )
    table(DIR / "records.csv", pd.DataFrame(results))
    dump(
        DIR / "audit.json",
        dict(
            inputs=len(info),
            unique=len(grid),
            files={k: digest(DIR / k) for k in ("records.csv", "conditions.csv")},
            source=digest(__file__),
        ),
    )


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--limit", type=int)
    options = cli.parse_args()
    init()
    run(options.limit)


if __name__ == "__main__":
    main()
