"""从截至月末的独立信号观察选择不同买点，并保留各规则的分数及当值依据。"""

import argparse
from itertools import product
from time import perf_counter
import numpy as np
import pandas as pd
from numba import njit
from . import catalog_speed as fast, nested, relearn as rl, signal_history as sh
from .common import init, table, digest, dump
from ..settings import require

DIR = sh.DIR / "ranking"
CYCLES = (1, 3, 6)
LIMITS = (1, 8)
SHRINK = (0.5, 0.0, 0.25, 0.75)
STYLES = ("截尾均值", "对数均值", "重胜率", "重下行", "重均值", "样本总量")
CHANNELS = ("平均", "最弱")
UNIVERSE = ("全部", "活跃")
WINDOWS = (*sh.WINDOWS, -1)
INVALID = -1e8
FIELDS = ["window", "style", "channel", "minimum", "shrink", "universe", "months"]


def grid():
    return (
        pd.DataFrame(
            product(WINDOWS, STYLES, CHANNELS, LIMITS, SHRINK, UNIVERSE, CYCLES),
            columns=FIELDS,
        )
        .rename_axis("rank_id")
        .reset_index()
    )


def values(v):
    entries, closed, wins, raw, loss, clipped = v[..., :6].transpose(3, 0, 1, 2)
    w = (wins - 0.5 * closed) / (closed + 20.0)
    d = np.sqrt(loss / (entries + 20.0))
    g = clipped / (entries + 20.0)
    full = raw / (entries + 20.0)
    return np.stack(
        (
            g + 0.08 * w - 0.25 * d,
            full + 0.08 * w - 0.25 * d,
            g + 0.16 * w - 0.25 * d,
            g + 0.08 * w - 0.5 * d,
            2 * g + 0.08 * w - 0.25 * d,
            clipped + 0.08 * (wins - 0.5 * closed) - 0.25 * np.sqrt(loss),
        ),
        axis=1,
    )


def make(v):
    # v 维度为入场窗口、风险情景、专家、统计项
    raw = values(v)
    minimum = v[:, :, :, 1].min(axis=1)
    idx = [sh.WINDOWS.index(h) for h in (240, 480, 720)]
    scores = np.concatenate((raw, raw[idx].mean(axis=0, keepdims=True)))
    minimum = np.concatenate((minimum, minimum[idx].min(0, keepdims=True)))
    scores = np.stack((scores.mean(axis=2), scores.min(axis=2)), axis=2)
    eligible = minimum[:, None, :] >= np.array(LIMITS)[None, :, None]
    return np.where(eligible[:, None, None], scores[:, :, :, None], INVALID).reshape(
        -1, v.shape[2]
    )


@njit(cache=True)
def nominate(scores, typ, templates):
    out = np.full((len(scores), 2, 4), -1, np.int16)
    support = np.zeros((len(scores), 2, 2), np.int16)
    for i in range(len(scores)):
        order = np.argsort(-scores[i], kind="mergesort")
        used = np.zeros((2, 18), np.bool_)
        numbers = np.zeros(2, np.int32)
        for j in order:
            if scores[i, j] <= -1e7:
                break
            for k in range(2):
                if k == 1 and templates[j] != 3 and templates[j] != 6:
                    continue
                support[i, k, 0] += 1
                support[i, k, 1] += int(scores[i, j] > 0.0)
                if not used[k, typ[j]] and numbers[k] < 4:
                    out[i, k, numbers[k]] = j
                    numbers[k] += 1
                    used[k, typ[j]] = True
    return out, support


def leaders(v, book):
    raw = make(v)
    templates = book.template.to_numpy()
    typ = pd.factorize(book.setup)[0].astype(np.int32)
    require(typ.min() >= 0 and typ.max() < 18, "买点编码有误")
    med = fast.medians(raw, templates)
    sr = np.asarray(SHRINK)[None, :, None]
    scores = np.round(
        ((1.0 - sr) * raw[:, None] + sr * med[:, None]).reshape(-1, len(book)), 12
    )
    idx, ratio = nominate(scores, typ, templates)
    return idx.reshape(-1, 4), ratio.reshape(-1, 2), scores


def clock(days, pts, fresh):
    # 月末更新。跨段首日使用上年末资料。半年或季度按自然月末处理。
    out = np.empty((len(CYCLES), len(days)), np.int16)
    for j, c in enumerate(CYCLES):
        choices = (np.array([int(d[4:6]) % c == 0 for d in days[pts]])) | (
            (pts == 0) & fresh
        )
        eligible = np.flatnonzero(choices)
        last = np.searchsorted(pts[eligible], np.arange(len(days)), side="right") - 1
        out[j] = np.where(last >= 0, eligible[last], -1)
    return out


def rank(stage, obs, book, target):
    start = perf_counter()
    picks = []
    positive = []
    checks = []
    meta = grid()
    dates = obs["days"]
    for h, metrics in enumerate(obs["metrics"]):
        ids, above, scores = leaders(metrics, book)
        if h % 11 == 0:
            candidates = meta[meta.months == 1].reset_index(drop=True)
            for j in np.linspace(0, len(candidates) - 1, 24, dtype=int):
                line = candidates.iloc[j]
                values = scores[j // len(UNIVERSE)]
                allow = (values > -1e7) & (
                    (line.universe == "全部") | book.template.isin((3, 6))
                )
                ranked = (
                    book[allow]
                    .assign(score=values[allow])
                    .sort_values("score", ascending=False, kind="stable")
                    .drop_duplicates("setup")
                    .head(4)
                )
                require(
                    ranked.index.tolist() == ids[j, ids[j] >= 0].tolist(),
                    "排序与逐行筛选不符",
                )
                checks.append(
                    dict(
                        date=dates[obs["points"][h]],
                        rank_id=line.rank_id,
                        first=int(ids[j, 0]),
                    )
                )
        picks.append(ids)
        positive.append(above)
    source = clock(dates, obs["points"], stage == "recent")
    require(
        len(ids) * len(CYCLES) == len(meta) and not (source >= len(picks)).any(),
        "排名映射无效",
    )
    target.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        target / (stage + ".npz"),
        picks=np.stack(picks, axis=1),
        positive=np.stack(positive, axis=1),
        source=source,
        days=dates,
    )
    table(target / (stage + ".csv"), pd.DataFrame(checks))
    print(
        stage,
        len(meta),
        len(checks),
        len(picks),
        round(perf_counter() - start, 2),
        flush=True,
    )


def produce(primary, dest):
    book = pd.read_csv(nested.read(primary, "experts.csv"))
    table(dest / "methods.csv", grid())
    files = ["methods.csv"]
    for stage in rl.STAGES:
        rank(stage, sh.load(stage, primary), book, dest)
        files += [stage + ".npz", stage + ".csv"]
    dump(
        dest / "audit.json",
        dict(
            source=digest(__file__),
            base=digest(primary / "audit.json"),
            files={k: digest(dest / k) for k in files},
        ),
    )


def main():
    argparse.ArgumentParser().parse_args()
    init()
    produce(sh.DIR / "primary", DIR)


if __name__ == "__main__":
    main()
