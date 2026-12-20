"""在 tmp 重新生成信号、退出路径、归因与反证。默认只比较，--export 仅能写入本研究的新目录。"""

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
STEPS = (
    "grid",
    "expand",
    "clocks",
    "accounts",
    "simple",
    "sprint",
    "shortlist",
    "bridge",
    "stress",
    "sequence",
    "impact",
    "diagnosis",
    "balance",
    "spread",
    "portfolios",
    "pressure",
    "family",
    "inference",
    "frontier",
    "limits",
    "partial",
    "route",
    "triple",
    "challenge",
    "sleeves",
    "funds",
    "miss",
    "adversary",
    "weights",
    "source",
    "joint",
    "jointcheck",
    "multiplicity",
    "roll",
    "rollcheck",
    "universecheck",
    "control",
    "ties",
)


def work(root, target, phase):
    from unittest.mock import patch

    from threadpoolctl import threadpool_limits

    root = root.resolve(strict=True)
    if (
        root.parent != TMP.resolve(strict=True)
        or not root.name.startswith("auction_check_")
        or any(root.iterdir())
    ):
        raise ValueError("要求一次性临时目录")
    for d in ("shared", "regime", "nb"):
        (root / d).mkdir()
    from research.auction_v4_20261219.reproduce import stage
    from research.d2w_v4_20261220 import __main__ as archive

    with threadpool_limits(limits=1, user_api="blas"):
        stage("inputs", root)
        from . import suite

        tables, packed = suite.compute(phase)
        with patch.object(archive, "PACKED", packed):
            files = archive.archive(tables)
    print(phase, len(tables), "表", sum(map(len, tables.values())), "行", flush=True)
    if target:
        target.mkdir()
        for name, body in files.items():
            with (target / name).open("xb") as fd:
                fd.write(body)
    else:
        archive.check(files, HERE / phase)
        print("与归档逐表一致。", flush=True)


def main():
    if not __debug__:
        raise RuntimeError("复核依赖断言，不能关闭")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", choices=STEPS)
    parser.add_argument("--work", type=Path, help=argparse.SUPPRESS)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--export", type=Path)
    group.add_argument("--check-report", action="store_true")
    args = parser.parse_args()
    if args.check_report:
        from . import review

        return review.verify()
    target = None
    if args.export:
        target = (HERE / args.export).resolve()
        if target.parent != HERE or target.exists() or not args.phase:
            parser.error("仅可导出单阶段到本研究下未存在的目录")
    if args.work:
        assert args.phase is not None
        return work(args.work, target, args.phase)
    TMP.mkdir(exist_ok=True)
    start = monotonic()
    for phase in [args.phase] if args.phase else STEPS:
        with TemporaryDirectory(prefix="auction_check_", dir=TMP) as folder:
            env = dict(
                os.environ,
                NUMBA_NUM_THREADS="12",
                OPENBLAS_NUM_THREADS="1",
                MKL_NUM_THREADS="1",
                OMP_NUM_THREADS="4",
                NUMBA_CACHE_DIR=str(Path(folder) / "nb"),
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
                    phase,
                    *(["--export", str(target)] if target else []),
                ],
                env=env,
                cwd=BASE,
                check=True,
            )
    print(f"复现结束。临时目录已关闭。耗时 {monotonic() - start:.1f} 秒。")


if __name__ == "__main__":
    main()
