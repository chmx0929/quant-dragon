"""默认离线校验。--replay 从冻结历史包重建，只比较，不写入原有证据。"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

TMP = Path(__file__).resolve().parents[3] / "tmp"


def replay(threads):
    # 在载入数值库前指定此进程使用的缓存。研究入口始终先新建空目录。
    TMP.mkdir(exist_ok=True)
    t0 = monotonic()
    with TemporaryDirectory(prefix="auction_check_", dir=TMP) as work:
        root = Path(work)
        for sub in ("shared", "regime", "nb"):
            (root / sub).mkdir()
        os.environ.update(
            NUMBA_NUM_THREADS=str(threads),
            NUMBA_CACHE_DIR=str(root / "nb"),
            OPENBLAS_NUM_THREADS="1",
            MKL_NUM_THREADS="1",
        )
        from research.auction_v4_20261219.reproduce import stage

        stage("inputs", root)
        from threadpoolctl import threadpool_limits

        from .. import inputs
        from . import archive, diagnostics, fallback, grid

        with threadpool_limits(limits=1, user_api="blas"):
            data, env = inputs.prior.rebuild()
            print("重建行情", round(monotonic() - t0, 1), flush=True)
            result = grid.run(data)
            archive.compare("search", result)
            raw = {k: v for k, v in env.a.raw.items() if v is not None}
            detail = diagnostics.study(data, raw, result["config"])
            archive.compare("details", detail)
            archive.compare("fallbacks", fallback.replay(data))
            archive.compare("minute", fallback.replay(data, raw))
            print("重建总秒数", round(monotonic() - t0, 1), flush=True)


def main():
    cmd = argparse.ArgumentParser()
    cmd.add_argument("--replay", action="store_true")
    cmd.add_argument("--threads", type=int, default=12)
    args = cmd.parse_args()
    if not __debug__:
        cmd.error("复核必须启用断言")
    if args.replay:
        replay(args.threads)
    from . import report

    report.verify()


if __name__ == "__main__":
    main()
