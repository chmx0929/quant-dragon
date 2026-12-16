"""逐组计算 1,241 条线、282 个市场门、5 个追价上限和 419 组退出。按路径去重并无损分块。"""

from hashlib import sha256
import argparse
import json
from time import perf_counter
import numpy as np
import pandas as pd
import zstandard
from . import line_index as li, nested, shape_kernel as sk, shape_cross as sc
from .common import init, dump, digest
from ..settings import require

DIR = li.DIR / "replay"
CHUNK = 2048
SAMPLES = {
    "past": ("past", 2018, 2022),
    "pre2020": ("past", 2020, 2022),
    "formation": ("recent", 2022, 2025),
    "recent": ("recent", 2022, 2027),
    "later": ("recent", 2025, 2027),
}
GAPS = li.recipes.GAPS


def archive(raw):
    encoded = zstandard.ZstdCompressor(level=2, write_checksum=True).compress(raw)
    require(zstandard.ZstdDecompressor().decompress(encoded) == raw, "分块压缩未通过")
    return encoded


def stream(folder):
    info = json.loads((folder / "audit.json").read_bytes())
    src = nested.read(folder, "scores.zst")
    decompress = zstandard.ZstdDecompressor()
    with src.open("rb") as file:
        for first, last, size, h in info["chunks"]:
            z = file.read(size)
            require(sha256(z).hexdigest() == h, "分块哈希变化")
            x = decompress.decompress(z)
            yield (
                first,
                last,
                np.frombuffer(x, dtype=sk.DTYPE).reshape(last - first, 419),
            )
        require(not file.read(1), "未消耗的额外数据")


def replay(tag, risk, limit=0):
    tic = perf_counter()
    stage, lo, hi = SAMPLES[tag]
    z = li.load(stage, risk)
    z.first = max(0, int(z.days.searchsorted(str(lo) + "0101")) - 1)
    z.stop = int(z.days.searchsorted(str(hi) + "0101"))
    module = digest(__file__)
    stamp = digest(z.root / "audit.json")
    target = DIR / str(risk) / (tag + ("_test" if limit else ""))
    target.mkdir(parents=True, exist_ok=True)
    if not limit and (target / "audit.json").exists():
        meta = json.loads((target / "audit.json").read_bytes())
        require(
            meta["source"] == module
            and meta["origin"] == stamp
            and meta["kernel"] == digest(sk.__file__),
            "口径变化",
        )
        nested.read(target, "scores.zst")
        print("unchanged", tag, flush=True)
        return
    a, b, g = sk.intervals(z.sales, z.when, z.codes, z.opening, z.mark, z.stop, z.zero)
    n = len(z.start) - 1
    end = min(limit, n) if limit else n
    rng = np.random.default_rng(202612160621)
    print(tag, n, z.first, z.stop, round(perf_counter() - tic, 2), flush=True)
    reference = pd.read_parquet(nested.read(li.lm.DIR, "performance.parquet"))
    base = reference[(reference.risk == risk) & (reference.begin == lo)].sort_values(
        "line"
    )
    ids = z.mapping[:, 33, 0]
    reference = base[["n", "w", "equity", "dd"]].to_numpy(float)
    count = 0
    trials = 0
    chunks = []
    with (target / "scores.zst").open("wb") as f:
        for k in range(0, end, CHUNK):
            last = min(end, k + CHUNK)
            out = np.empty((last - k, 419), sk.DTYPE)
            sk.replay(out, z.start, z.pos, z.when, g, b, a, z.first, z.stop, k)
            require(
                (out["n"] >= out["w"]).all()
                and (out["w"] >= 0).all()
                and (out["equity"] >= 0).all()
                and np.isfinite(out["equity"]).all()
                and (out["dd"] >= 0).all()
                and (out["dd"] <= 1).all(),
                "收益、回撤或笔数异常",
            )
            if tag != "formation":
                check = np.flatnonzero((ids >= k) & (ids < last))
                if len(check):
                    values = out[ids[check] - k, 183]
                    require(
                        np.allclose(
                            np.column_stack([values[h] for h in sk.DTYPE.names]),
                            reference[check],
                            rtol=1e-10,
                            atol=1e-10,
                        ),
                        "均线参考账户不符",
                    )
                    count += len(check)
            for _ in range(4):
                i = int(rng.integers(k, last))
                sc.check_one(z, out[i - k], i, int(rng.integers(419)))
                trials += 1
            blob = archive(out.tobytes())
            f.write(blob)
            chunks.append((k, last, len(blob), sha256(blob).hexdigest()))
            if k % (CHUNK * 12) == 0 or last == end:
                print(
                    tag,
                    last,
                    end,
                    round(f.tell() / 2**30, 4),
                    round(perf_counter() - tic, 2),
                    flush=True,
                )
    if not limit and tag != "formation":
        require(count == len(reference) == len(z.mapping), "未对齐全部买点对照")
    dump(
        target / "audit.json",
        dict(
            sample=tag,
            risk=risk,
            first=z.first,
            stop=z.stop,
            comparisons=count,
            trials=trials,
            chunks=chunks,
            paths=end,
            canonical=end * 419,
            tests=z.mapping.size * 419,
            source=module,
            kernel=digest(sk.__file__),
            origin=stamp,
            files={"scores.zst": digest(target / "scores.zst")},
        ),
    )
    print(
        "done",
        tag,
        end * 419,
        count,
        trials,
        round(perf_counter() - tic, 2),
        flush=True,
    )


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("parts", choices=list(SAMPLES), nargs="+")
    cli.add_argument("--limit", type=int, default=0)
    cli.add_argument("--risk", type=int, default=2)
    args = cli.parse_args()
    init()
    for tag in args.parts:
        replay(tag, args.risk, args.limit)


if __name__ == "__main__":
    main()
