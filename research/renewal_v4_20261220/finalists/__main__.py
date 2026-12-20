"""默认离线校验。--replay 从冻结历史包重建，只比较，不写入原有证据。"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

TMP = Path(__file__).resolve().parents[3] / "tmp"


def replay(threads, only=None):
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
        from . import (
            archive,
            context,
            dependence,
            details,
            failures,
            grid,
            intraday,
            regimes,
            resilience,
            review,
            stability,
            stress,
            trials,
            verification,
        )

        with threadpool_limits(limits=1, user_api="blas"):
            data, env = inputs.prior.rebuild()
            early = inputs.prior.rebuild(True)[0]
            raw = {k: v for k, v in env.a.raw.items() if v is not None}
            print("两段行情及原始分钟", round(monotonic() - t0, 1), flush=True)

            def stage_check(key, fn, *args):
                archive.compare(key, fn(*args))
                print("累计秒数", round(monotonic() - t0, 1), flush=True)

            if only == "failures":
                stage_check(
                    "failures",
                    failures.run,
                    data,
                    raw,
                    archive.read("search", "config"),
                )
                return
            if only == "review":
                stage_check(
                    "review", review.run, data, archive.read("search", "config")
                )
                return
            stage_check("search", grid.run, data)
            config = archive.read("search", "config")
            stage_check("details", details.run, data, early, raw, config)
            t = {
                k: archive.read("details", k)
                for k in (
                    "plans",
                    "nav",
                    "deals",
                    "orders",
                    "evidence",
                    "price_summary",
                )
            }
            stage_check("verification", verification.run, data, raw, t)
            stage_check("context", context.run, data, t)
            stage_check("regimes", regimes.run, data, config)
            stage_check("intraday", intraday.run, data, raw, config, t["price_summary"])
            stage_check("stress", stress.run, data, raw, config)
            stage_check("resilience", resilience.run, data, config)
            stage_check(
                "trials", trials.run, data, config, archive.read("search", "digests")
            )
            stage_check(
                "stability",
                stability.run,
                data,
                config,
                archive.read("stress", "paths"),
            )
            stage_check("dependence", dependence.run, data, config, t["deals"])
            stage_check("review", review.run, data, config)
            stage_check("failures", failures.run, data, raw, config)
            print("重建完成，耗时秒", round(monotonic() - t0, 1), flush=True)


def main():
    cmd = argparse.ArgumentParser()
    choice = cmd.add_mutually_exclusive_group()
    choice.add_argument("--replay", action="store_true")
    choice.add_argument("--only", choices=("review", "failures"))
    cmd.add_argument("--threads", type=int, default=12)
    args = cmd.parse_args()
    if not __debug__:
        cmd.error("复核必须启用断言")
    if args.replay or args.only:
        replay(args.threads, args.only)
    from . import report

    report.verify()


if __name__ == "__main__":
    main()
