"""同时改十二个参数的分布、逐轴改变、前段选型并锁定到后段。"""

from itertools import product
from time import perf_counter
import json

import pandas as pd
import numpy as np

from . import gross, utility, vicinity as v
from .common import table, init, digest, dump
from ..settings import require

K = 3**12
SHAPE = (3,) * 12
CENTER = K // 2
ANCHORS = (
    ("past", "full", 2022),
    ("past", "real2020", 2022),
    *(("recent", "until" + str(y), y + 1) for y in range(2022, 2026)),
)
QUANTILES = (0.1, 0.25, 0.5, 0.75, 0.9)


def source(kind, k, tag):
    folder = v.path(kind == "past") / str(k)
    records = json.loads((folder / "verified.json").read_bytes())
    sig = next(item for item in records["measures"] if item["split"] == tag)
    path = folder / (tag + ".parquet")
    require(digest(path) == sig["sha"], "参数实验文件变化")
    frame = pd.read_parquet(path)
    require(
        len(frame) == K
        and np.allclose(
            frame.combined, utility.frame(frame)[:, 0], atol=1e-8, rtol=1e-10
        ),
        "参数网格单元或评分错误",
    )
    frame["win"] = frame.w / frame.n.replace(0, np.nan)
    return frame


def smoothed(values, q):
    # 每个轴以 q 的概率重抽为三档之一。计算独立扰动下的期望，不读取评估期表现。
    y = values.reshape(SHAPE).astype(np.float64)
    for axis in range(len(SHAPE)):
        y = y * (1 - q) + y.mean(axis=axis, keepdims=True) * q
    return y.ravel()


def most_common(values, fraction):
    order = np.argsort(-values, kind="stable")[: max(1, int(len(values) * fraction))]
    rule = []
    for part in np.unravel_index(order, SHAPE):
        hist = np.bincount(part, minlength=3)
        rule.append(1 if hist[1] == hist.max() else int(np.argmax(hist)))
    return int(np.ravel_multi_index(tuple(rule), SHAPE))


def decide(values):
    z = np.where(values > -1e7, values, -10.0)
    near = smoothed(z, 0.125)
    broad = smoothed(z, 0.5)
    risk = np.sqrt(np.maximum(0, smoothed(z * z, 0.125) - near * near))
    common = most_common(z, 0.1)
    selected = {
        "基准": CENTER,
        "最优": int(z.argmax()),
        "小扰动": int(near.argmax()),
        "大扰动": int(broad.argmax()),
        "扰动下界": int((near - risk).argmax()),
        "高分区众数": common,
        "独立轴众数": most_common(z, 0.5),
    }
    return selected, near, broad, risk


def neighbours(index):
    center = list(np.unravel_index(index, SHAPE))
    for k, z in product(range(len(center)), range(3)):
        if center[k] != z:
            alt = center.copy()
            alt[k] = z
            yield k, z, int(np.ravel_multi_index(alt, SHAPE))


def descriptive(kind, k, tag, frame, control):
    front = v.path(kind == "past") / str(k)
    labels = pd.read_csv(front / "entry.csv")
    management = pd.read_csv(front / "management.csv")
    names = labels.columns.tolist() + management.columns.tolist()
    center = frame.iloc[CENTER]
    tags = dict(interval=kind, expert=k, label=v.UNITS[k], section=tag)
    axis = []
    for i, choice, row in neighbours(CENTER):
        param = labels.iloc[row // 729] if i < 6 else management.iloc[row % 729]
        axis.append(
            {
                **tags,
                "axis": names[i],
                "variant": choice,
                "number": param.iloc[i % 6],
                "index": row,
                **frame.iloc[row].to_dict(),
            }
        )
    test = frame.iloc[[x["index"] for x in axis]]
    stats = {
        **tags,
        "n_paths": len(frame),
        "raw_score_pct": float((frame.combined < center.combined).mean()),
        "n_changes": len(test),
    }
    for metric in ("win", "equity", "dd", "combined", "n"):
        stats[metric + "_center"] = center[metric]
        stats[metric + "_adjacent"] = test[metric].median()
        for qt, val in frame[metric].quantile(list(QUANTILES)).items():
            stats[metric + "_q" + str(int(qt * 100))] = val
    if kind == "recent":
        start = 2022 if tag == "full" else int(tag[-4:])
        ref = control.loc[start]
        for key in utility.CHOICES:
            delta = utility.frame(frame)[:, utility.CHOICES.index(key)] - ref[key]
            stats[key + "_share"] = float((delta > 0.0).mean())
            stats[key + "_adjshare"] = float((delta[test.index] > 0.0).mean())
    return stats, axis


def main():
    init()
    path = gross.DIR / "fixed/controls.csv"
    if not path.exists():
        path = gross.DIR / "pilots/comparison.csv"
    control = utility.annotate(
        pd.read_csv(path, float_precision="round_trip").query("algo=='online'")
    ).set_index("begin")
    folder = gross.DIR / "neighborhood"
    method = []
    hist = []
    local = []
    gates = []
    start_time = perf_counter()
    for k in v.AT:
        for kind in ("recent", "past"):
            x = pd.read_csv(folder / kind / str(k) / "gates.csv")
            gates.append(x.assign(period=kind))
            tags = (
                ["full", "real2020"]
                if kind == "past"
                else ["full", "since2023", "since2024", "since2025", "since2026"]
            )
            for stage in tags:
                obs = source(kind, k, stage)
                stats, axis = descriptive(kind, k, stage, obs, control)
                hist.append(stats)
                local.extend(axis)
        for kind, stage, begin in ANCHORS:
            fit = source(kind, k, stage)
            measure = source(
                "recent", k, "full" if begin == 2022 else "since" + str(begin)
            )
            configs, near, broad, spread = decide(fit.combined.to_numpy())
            comparison = np.corrcoef(
                fit.combined.to_numpy(), measure.combined.to_numpy()
            )[0, 1]
            for key, row in configs.items():
                ids = [i for _, _, i in neighbours(row)]
                item = measure.iloc[row]
                method.append(
                    dict(
                        expert=k,
                        label=v.UNITS[k],
                        kind=kind,
                        train=stage,
                        begin=begin,
                        objective=key,
                        selected=row,
                        raw=fit.combined.iat[row],
                        near=near[row],
                        broad=broad[row],
                        sigma=spread[row],
                        corr=comparison,
                        transfer_adjacent=measure.combined.iloc[ids].median(),
                        **item.to_dict(),
                    )
                )
        print("done", k, round(perf_counter() - start_time, 1), flush=True)
    x = pd.DataFrame(method)
    for name, z in [
        ("stability", pd.DataFrame(hist)),
        ("single_axis", pd.DataFrame(local)),
        ("transfer", x),
        ("comparisons", pd.concat(gates, ignore_index=True)),
    ]:
        table(folder / (name + ".csv"), z)
    dump(
        folder / "summary.json",
        dict(
            metrics=K,
            candidates=list(v.AT),
            sensitivity=len(local),
            transfer=len(x),
            sha=digest(folder / "transfer.csv"),
        ),
    )
    print(
        x[x.objective.eq("最优")][
            ["expert", "train", "begin", "n", "win", "equity", "dd"]
        ]
        .round(4)
        .to_string(index=False),
        flush=True,
    )


if __name__ == "__main__":
    main()
