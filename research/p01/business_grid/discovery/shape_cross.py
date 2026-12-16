"""逐一计算所有形态表决、市场、开盘价差和退出规则。每条独立路径保留四项底数。"""

import argparse
import json
from time import perf_counter
from types import SimpleNamespace
import numpy as np
import pandas as pd

from . import shape_source as ss, shape_kernel as sk, relearn as rl, nested
from . import early_settlement as es
from .common import init, dump, digest
from ..settings import require

DIR = ss.DIR / "results"
SAMPLES = {
    "past": ("past", 2017, 2022),
    "recent": ("recent", 2022, 2027),
    "formation": ("recent", 2022, 2025),
    "later": ("recent", 2025, 2027),
    "pre2020": ("past", 2020, 2022),
}
BATCH = 4096


def load(tag, stage=2):
    region, lo, hi = SAMPLES[tag]
    root = ss.DIR / str(stage) / region
    source = rl.raw(region == "past")
    with np.load(nested.read(root, "index.npz")) as f:
        z = SimpleNamespace(**{k: f[k] for k in f.files})
    z.pos = np.load(nested.read(root, "positions.npy"), mmap_mode="r")
    z.first = max(0, int(z.days.searchsorted(f"{lo}0101")) - 1)
    z.stop = int(z.days.searchsorted(f"{hi}0101"))
    z.begin = lo
    z.root = root
    z.opening, z.mark = source.prices[-2:]
    es.refresh(z, source.codes, region)
    require(
        np.array_equal(source.days, z.days)
        and z.start[-1] == len(z.pos)
        and np.min(z.pos) >= 0
        and np.max(z.pos) < len(z.sales)
        and np.all(z.when[:, None] + 2 <= z.sales)
        and z.sales.shape[1] == 419
        and z.mapping.shape == (6480, 37, 5),
        "事件索引错误",
    )
    return z


def check_one(z, scores, index, k):
    a, b = z.start[index : index + 2]
    seq = z.pos[a:b]
    require((np.diff(z.when[seq]) > 0).all(), "同日重复候选")
    control = sk.full(
        z.when, seq, z.opening, z.mark, z.codes, z.sales, z.first, z.stop, k
    )
    record = scores[k]
    require(
        np.allclose(record.tolist(), control, atol=1.0e-10, rtol=1.0e-10),
        "账户不一致 " + str((index, k, record, control)),
    )


def validate(z, scores, tag):
    trials = 0
    if tag != "formation":
        frame = pd.read_parquet(nested.read(z.root, "base.parquet"))
        base = frame.loc[frame.begin.eq(z.begin)].sort_values("id")
        m, c, k = ss.BASE
        got = scores[z.mapping[:, m, c], k]
        require(
            len(base) == len(z.mapping)
            and all(
                np.allclose(base[name], got[name], rtol=1.0e-10, atol=1.0e-10)
                for name in rl.bank.DAILY
            ),
            "常用参数核对不通过",
        )
        trials += len(base)
    return trials


def run(tag, stage, limit):
    tic = perf_counter()
    z = load(tag, stage)
    folder = DIR / str(stage) / tag
    folder.mkdir(exist_ok=True, parents=True)
    result = folder / "scores.npy"
    meta = folder / "audit.json"
    stamps = dict(
        input=digest(z.root / "audit.json"),
        settlement=digest(es.DIR / SAMPLES[tag][0] / "audit.json"),
        corrections=digest(es.__file__),
        kernel=digest(sk.__file__),
        runner=digest(__file__),
    )
    if meta.is_file():
        q = json.loads(meta.read_bytes())
        require(q["signatures"] == stamps, "计算口径变化")
        nested.read(folder, "scores.npy")
        print("verified", tag, flush=True)
        return
    a, b, g = sk.intervals(z.sales, z.when, z.codes, z.opening, z.mark, z.stop, z.zero)
    print(
        tag,
        len(g),
        len(z.start) - 1,
        z.first,
        z.stop,
        round(perf_counter() - tic, 2),
        flush=True,
    )
    m = len(z.start) - 1
    end = min(m, limit) if limit else m
    if limit:
        out = np.empty((end, len(z.sales[0])), dtype=sk.DTYPE)
    else:
        out = np.lib.format.open_memmap(
            result, mode="w+", shape=(end, len(z.sales[0])), dtype=sk.DTYPE
        )
    rng = np.random.default_rng(20261216)
    tested = 0
    for start in range(0, end, BATCH):
        stop = min(end, start + BATCH)
        chunk = out[start:stop]
        sk.replay(chunk, z.start, z.pos, z.when, g, b, a, z.first, z.stop, start)
        for rep in range(5):
            i = int(rng.integers(start, stop))
            k = int(rng.integers(419))
            check_one(z, out[i], i, k)
            tested += 1
        require(
            (chunk["w"] <= chunk["n"]).all()
            and (chunk["w"] >= 0).all()
            and np.isfinite(chunk["equity"]).all()
            and (chunk["equity"] >= 0).all()
            and (chunk["dd"][chunk["equity"] == 0] == 1).all()
            and (chunk["dd"] >= 0).all()
            and (chunk["dd"] <= 1).all(),
            "无效账户",
        )
        if start % (BATCH * 4) == 0 or stop == end:
            print(tag, stop, end, round(perf_counter() - tic, 2), flush=True)
    if limit:
        print("test", tested, flush=True)
        return
    tested += validate(z, out, tag)
    out.flush()
    del out
    dump(
        meta,
        dict(
            mode=tag,
            stage=stage,
            signatures=stamps,
            entries=z.mapping.size,
            series=end,
            cases=z.mapping.size * 419,
            canonical=end * 419,
            checks=tested,
            first=z.first,
            stop=z.stop,
            timing=round(perf_counter() - tic, 2),
            files={"scores.npy": digest(result)},
        ),
    )
    print(
        "finished", tag, end * 419, tested, round(perf_counter() - tic, 2), flush=True
    )


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("tag", choices=tuple(SAMPLES), nargs="+")
    cli.add_argument("--stage", type=int, choices=(1, 2, 3), default=2)
    cli.add_argument("--limit", type=int, default=0)
    args = cli.parse_args()
    init()
    for mode in args.tag:
        run(mode, args.stage, args.limit)


if __name__ == "__main__":
    main()
