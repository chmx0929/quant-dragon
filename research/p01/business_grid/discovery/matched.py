"""固定原股池或历史风险补全股池，按各自基准精确计数。引擎只在当前研究进程中切换。"""

from hashlib import sha256
from pathlib import Path
from unittest.mock import patch
import argparse
import pandas as pd
from . import crossover
from .common import ROOT, init, table
from .. import by_strategy as ds, full_cross as fc, summarize
from ..settings import require

DIR = ROOT / "matched"


def inject(source, ref):
    substitutions = {
        b"13.55989340342811": str(float(ref.equity)).encode(),
        b"0.21615473511444838": str(float(ref.dd)).encode(),
        b"nw*16>=9*nc": f"nw*{int(ref.n)}>={int(ref.w)}*nc".encode(),
    }
    for old, new in substitutions.items():
        require(old in source, "对照阈值表达式变化")
        source = source.replace(old, new)
    return source


def run(opt):
    init()
    settings = pd.read_csv(ROOT / "fixed/summary.csv", float_precision="round_trip")
    hit = settings[
        (settings.algo == "online")
        & (settings["pool"] == opt.pool)
        & (settings.market == "full")
        & (settings.book == "base")
    ].copy()
    require(len(hit) == 1, "基准非唯一")
    hit["mode"] = "online"
    ref = hit.iloc[0]
    dest = DIR / opt.pool
    table(dest / "fixed.csv", hit[["mode", "equity", "dd", "n", "w", "win"]])
    src = (
        b"#define BY_STRATEGY\n"
        + Path(ds.__file__).with_name("cross.cu").read_bytes()
        + b"\n"
        + Path(ds.__file__).with_name("detail.cu").read_bytes()
    )
    compiled = inject(src, ref)
    tag = sha256(compiled.replace(b"\r\n", b"\n")).hexdigest()
    old = fc.grid_hash

    def fingerprint(x, b, s):
        return sha256((old(x, b, s) + tag).encode()).hexdigest()

    class ReferenceDevice(fc.Device):
        def compile(self, _):
            super().compile(compiled)

    print("same pool", opt.pool, ref.equity, ref.dd, ref.n, ref.w, tag[:12], flush=True)
    with (
        patch.object(crossover, "DIR", DIR),
        patch.object(crossover, "OUT", dest),
        patch.object(fc, "OUT", dest),
        patch.object(summarize, "OUT", dest),
        patch.object(fc, "grid_hash", fingerprint),
        patch.object(ds, "StrategyDevice", ReferenceDevice),
    ):
        crossover.run(opt)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("task", choices=("cpu", "gpu", "compare", "control"))
    parser.add_argument(
        "--pool",
        default="all",
        choices=("pool", "all", "repaired", "repaired_pct", "conservative"),
    )
    parser.add_argument(
        "--modes", nargs="+", choices=crossover.MODES, default=crossover.CORE
    )
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()
    args.book = "base"
    run(args)


if __name__ == "__main__":
    main()
