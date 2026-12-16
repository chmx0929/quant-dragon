"""反弹切换与两侧多窗口的完整网格，按独立起点保存无损结果。"""

from hashlib import sha256
import argparse
from time import perf_counter
import numpy as np
import pandas as pd
import zstandard
from . import (
    leg_engine as le,
    line_cross as lc,
    nested,
    pair_clock as clock,
    pair_cross as pc,
    pair_thresholds as pt,
    reversal_base as rb,
    signal_history as sh,
)
from .common import init, table, dump, digest
from ..settings import require

DIR = rb.DIR / "cross"
GATES = ((2, 2), (2, 3), (1, 3), (9, 3), (1, 2), (9, 2), (-1, 2))
SHAPES = (
    "advance_launch",
    "advance_line",
    "trend_line",
    "stops_line",
    "trend_launch",
    "stops_launch",
    "band_launch",
)
RISK = (1, 2, 3)
DEFAULT = (0, 0, 5, 5)
N = 1241
AIMS = (5, 673, 678)


def signals(stage, z):
    root = pt.DIR / "all"
    methods = pd.read_csv(nested.read(root, "methods.csv"))
    g = methods[
        (methods.family == "band")
        & (methods.level == 54)
        & (methods.other == 5)
        & (methods.period == 1)
    ]
    require(len(g) == 1, "未找到迟滞区间")
    with np.load(nested.read(root, "masks.npz")) as f:
        t = f["days"]
        at = t.searchsorted(z.days)
        require(np.array_equal(t[at], z.days), "日历未对齐")
        b = f["mask"][int(g.path.iloc[0]), at]
    return [z.view[2][:, i] if i >= 0 else b for i, _ in GATES]


def write(root, values, ma, mb, count):
    root.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(root / "pairs.npz", first=ma, second=mb)
    blob = lc.archive(values.tobytes())
    (root / "scores.zst").write_bytes(blob)
    dump(
        root / "audit.json",
        dict(
            shape=values.shape,
            nominal=int(len(ma) * len(mb) * len(values)),
            checks=count,
            source=digest(__file__),
            engine=digest(le.__file__),
            files={
                "pairs.npz": digest(root / "pairs.npz"),
                "scores.zst": sha256(blob).hexdigest(),
            },
        ),
    )


def read(root):
    import json

    info = json.loads((root / "audit.json").read_bytes())
    require(info["engine"] == digest(le.__file__), "训练引擎变动")
    with np.load(nested.read(root, "pairs.npz")) as f:
        ma, mb = f["first"], f["second"]
    compressed = nested.read(root, "scores.zst").read_bytes()
    raw = zstandard.ZstdDecompressor().decompress(compressed)
    return np.frombuffer(raw, pc.DTYPE).reshape(info["shape"]), ma, mb


def positions(root, tag, k, d, risk):
    return root / tag / str(k) / str(d) / str(risk)


def execute(stage, limit):
    early = stage == "past"
    root = DIR / ("pilot" if limit else "all")
    dest = root / ("summary_" + stage)
    tic = perf_counter()
    z = sh.original(early)
    gates = signals(stage, z)
    menu = rb.lm.windows()
    n = limit or N
    require(n <= N == len(menu) and n > 5, "窗口数量不符")
    table(dest / "menu.csv", menu.iloc[:n])
    features = []
    rng = np.random.default_rng(202612160642)
    keys = [(x, y) for x in AIMS for y in AIMS if max(x, y) < n]
    example = []
    ref = pd.read_parquet(nested.read(pt.pp.DIR, "metrics.parquet"))
    for risk in RISK:
        plans = []
        for branch in range(4):
            p = rb.get(stage, branch, risk)
            plans.append((p.p[:n], p.s[:n]))
        for tag, (old, years, _) in pc.SAMPLES.items():
            if old != early:
                continue
            first, stop = clock.aligned(z, tag)
            for k, (_, off) in enumerate(GATES):
                for d in (0, 1):
                    check = np.vstack([np.asarray(keys), rng.integers(n, size=(24, 2))])
                    out, ma, mb, count = le.grid(
                        plans[d], plans[off], gates[k], first, stop, z.prices[2:], check
                    )
                    if not k and not d and tag != "formation":
                        manual = ref[
                            (ref.id == 26)
                            & (ref.risk == risk)
                            & (ref.delay == 0)
                            & ref["sample"].eq(tag)
                        ].sort_values("begin")
                        actual = out[:, ma[5], mb[5]]
                        require(
                            np.allclose(
                                np.column_stack([actual[f] for f in pc.DTYPE.names]),
                                manual[list(pc.DTYPE.names)],
                                atol=1e-10,
                                rtol=1e-10,
                            ),
                            "单日切换复核失败",
                        )
                    for x, y in keys:
                        for year, r in zip(years, out[:, ma[x], mb[y]], strict=True):
                            example.append(
                                dict(
                                    risk=risk,
                                    tag=tag,
                                    begin=year,
                                    gate=k,
                                    definition=d,
                                    yes=x,
                                    no=y,
                                    **{h: r[h] for h in pc.DTYPE.names},
                                )
                            )
                    target = positions(root, tag, k, d, risk)
                    write(target, out, ma, mb, count)
                    features.append(
                        dict(
                            risk=risk,
                            tag=tag,
                            gate=k,
                            definition=d,
                            nominal=len(years) * n * n,
                            paths=out.size,
                            checks=count,
                            sha=digest(target / "audit.json"),
                        )
                    )
                if k % 3 == 0:
                    print(
                        stage,
                        risk,
                        tag,
                        k,
                        len(features),
                        round(perf_counter() - tic, 1),
                        flush=True,
                    )
    summary = pd.DataFrame(features)
    basic = pd.DataFrame(example)
    basic["win"] = basic.w / basic.n.replace(0, np.nan)
    table(dest / "checks.csv", summary)
    table(dest / "sample.csv", pt.utility.annotate(basic))
    paths = int(summary.nominal.sum())
    require(
        paths == n * n * len(GATES) * 2 * 3 * (4 if early else 8), "反弹机会数量不符"
    )
    dump(
        dest / "audit.json",
        dict(
            tests=paths,
            activities=int(summary.paths.sum()),
            checks=int(summary.checks.sum()),
            source=digest(__file__),
            files={p.name: digest(p) for p in dest.glob("*.csv")},
        ),
    )
    print(
        stage,
        paths,
        int(summary.paths.sum()),
        int(summary.checks.sum()),
        round(perf_counter() - tic, 2),
        flush=True,
    )


def main():
    init()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()
    for stage in ("past", "recent"):
        execute(stage, args.limit)


if __name__ == "__main__":
    main()
