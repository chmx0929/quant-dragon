"""从封存验证包重建面板，始终在临时目录解包，不改过去归档。"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

HERE = Path(__file__).resolve().parent
BASE = HERE.parents[1]
TMP = BASE / "tmp"
PHASES = (
    "reference",
    "middle",
    "wide",
    "cross",
    "sobol",
    "local",
    "continuation",
    "guard",
    "triple",
    "matched",
    "reselect",
    "catalog",
    "history",
    "evidence",
    "effects",
    "collision",
    "linkage",
    "integrity",
    "prices",
    "sensitivity",
    "upstream",
    "examples",
    "resample",
    "population",
    "tiers",
    "blocked",
    "confirm",
    "challenge",
    "further",
    "extra_loss",
    "correction",
    "uncertainty",
    "timing",
    "capital",
    "graded",
    "failures",
    "frontier",
    "followthrough",
    "bridge",
    "auctionproof",
    "credible",
    "neighbors",
    "stability",
    "minuteprice",
    "boundary",
    "tail",
    "allocation",
    "footprint",
    "overlap",
    "cycles",
    "gates",
    "holding",
)


def work(root, phases, export):
    from threadpoolctl import threadpool_limits

    root = root.resolve(strict=True)
    if (
        root.parent != TMP.resolve()
        or not root.name.startswith("auction_check_")
        or any(root.iterdir())
    ):
        raise ValueError("需要新建的隔离工作目录")
    for k in ("shared", "regime", "nb"):
        (root / k).mkdir()
    from research.auction_v4_20261219.reproduce import stage

    with threadpool_limits(limits=1, user_api="blas"):
        start = monotonic()
        stage("inputs", root)
        from . import inputs, storage, suite

        inputs.check()
        data, env = inputs.rebuild()
        print("首名与行情重建", round(monotonic() - start, 1), flush=True)
        for name in phases:
            result = suite.compute(name, data, env)
            if export:
                storage.write(name, result)
            sizes = storage.compare(name, result)
            print("已逐表核对", name, sizes, round(monotonic() - start, 1), flush=True)
            del result


def main():
    cmd = argparse.ArgumentParser()
    cmd.add_argument("--phase", choices=PHASES, nargs="+")
    cmd.add_argument("--work", type=Path, help=argparse.SUPPRESS)
    cmd.add_argument(
        "--export", action="store_true", help="仅能在指定阶段尚无归档时写入新目录"
    )
    cmd.add_argument("--check-report", action="store_true")
    cmd.add_argument("--threads", type=int, default=12)
    a = cmd.parse_args()
    if not __debug__:
        cmd.error("计算不得关闭断言")
    if a.check_report:
        if a.export or a.work or a.phase:
            cmd.error("快速校验不能同时复算")
        from . import review

        return review.verify()
    phases = a.phase or PHASES
    if a.export and (
        not a.phase or any((HERE / "results" / k).exists() for k in phases)
    ):
        cmd.error("不能覆盖原有证据，请直接使用 --phase 做比对")
    if a.work:
        return work(a.work, phases, a.export)
    TMP.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="auction_check_", dir=TMP) as folder:
        env = dict(
            os.environ,
            NUMBA_CACHE_DIR=str(Path(folder) / "nb"),
            NUMBA_NUM_THREADS=str(a.threads),
            OPENBLAS_NUM_THREADS="1",
            MKL_NUM_THREADS="1",
            OMP_NUM_THREADS="4",
        )
        subprocess.run(
            [
                sys.executable,
                "-B",
                "-u",
                "-X",
                "utf8",
                "-m",
                __package__,
                "--work",
                folder,
                "--phase",
                *phases,
                *(["--export"] if a.export else []),
            ],
            env=env,
            cwd=BASE,
            check=True,
        )


if __name__ == "__main__":
    main()
