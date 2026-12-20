"""独立临时目录重放。只有显式指定全新研究子目录才导出，不允许改写已有结果。"""

from __future__ import annotations

import argparse
import hashlib
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

HERE = Path(__file__).resolve().parent
BASE = HERE.parents[1]
TMP = BASE / "tmp"
PIN = {
    "RESERVE_PLAN.md": "36f9b6cf25f45a7500fbcbe469a83e4a89640b4165d417d4a1fc37e5aff0e8dd",
    "CONTROL_PLAN.md": "d908e23999b81ce943161ff31241ca5685db4533b5df3f4540751bf10edf90f3",
    "CORRELATION_PLAN.md": "568131a6d7d30e660384dae6614869a5850ca95e059483c8ea21a102612fa213",
    "MARGINAL_PLAN.md": "1b50369acda3270ee70168f276b9ed2ee618f9ce8b3049fe0319d007fb11c04b",
    "CHECK_PLAN.md": "24b29c8f442ec146b5b7a22cc4ac3993adbd7a9dd05a7a97badbd37623b8ff9e",
    "EXTENSION.md": "64f3f0a12e8397e8e8207214576f810712851c41b104415f5eb25cdd423c3c7c",
    "JOINT_PLAN.md": "7ea8603f97eb8fcfc89ca212180cb01350bcf4707c4806387f3f6319b0dd83bd",
    "MIX_PLAN.md": "fda0da1ad4a75aeddd53f2396d184f5167697814a564159f9a49ad4e9b8e77e0",
    "PLAN.md": "6bbe464e1a8a854922dd0fbec7c62abc02840194f417a505e757e97b2d9996f5",
    "RISK_PLAN.md": "f43df46b7ffe751e6bf169a52fc71795aa9e644229484e094c6c5b6afa5344bd",
}
# 体量较大的逐日和网格明细进入单个压缩包，清单给出解压后的 SHA 与路径。
PACKED = set(
    """signals minute_source clock_signals clock_orders second_names second_source ledger bootstrap
    methods tilt common factor_grid factor_days decisions marks unclosed once variants by_quarter envelope
    duo_ledger cut_ledger duo_once random corr_check fault_pairs second priority margins frontier""".split()
)


def plans():
    if not __debug__:
        raise RuntimeError("不能关闭断言")
    for name, expected in PIN.items():
        raw = (HERE / name).read_bytes().replace(b"\r\n", b"\n")
        assert hashlib.sha256(raw).hexdigest() == expected, name


def work(root, export, appendix, correlation):
    from unittest.mock import patch

    from threadpoolctl import threadpool_limits

    root = root.resolve(strict=True)
    assert (
        root.parent == TMP.resolve(strict=True)
        and root.name.startswith("auction_check_")
        and not any(root.iterdir())
    )
    for name in ("shared", "regime", "nb"):
        (root / name).mkdir()
    from research.auction_v4_20261219.reproduce import stage
    from research.d2w_v4_20261220 import __main__ as history

    with threadpool_limits(limits=1, user_api="blas"):
        stage("inputs", root)
        if correlation:
            from .resilience import run

            tables = run()
            bundle = {
                "cor_grid",
                "cor_ledger",
                "cor_orders",
                "cor_pair_days",
                "cor_pair_lots",
            }
        elif appendix:
            from .companion import additional

            tables = additional()
            bundle = {"lean_days", "windows", "subsets"}
        else:
            from . import protocol

            print("独立复建原件与单多仓账户。", flush=True)
            job = protocol.second_half(protocol.first())
            tables = job.tables
            bundle = PACKED
        with patch.object(history, "PACKED", bundle):
            files = history.archive(tables)
    print(
        len(tables),
        "表",
        sum(len(y) for y in tables.values()),
        "行",
        flush=True,
    )
    if export:
        export.mkdir()
        for name, raw in files.items():
            with (export / name).open("xb") as fh:
                fh.write(raw)
    else:
        history.check(
            files,
            HERE
            / ("correlation" if correlation else "extra" if appendix else "results"),
        )
        print("逐表复算一致。", flush=True)


def main():
    plans()
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--work", type=Path, help=argparse.SUPPRESS)
    branches = p.add_mutually_exclusive_group()
    branches.add_argument(
        "--correlation", action="store_true", help="低相关和最差两次补充漏买检验"
    )
    branches.add_argument(
        "--appendix", action="store_true", help="独立核算补充仓贡献、简化组合与成交扰动"
    )
    options = p.add_mutually_exclusive_group()
    options.add_argument("--export", type=Path, help="只可导出到新建的研究子目录")
    options.add_argument(
        "--check-report", action="store_true", help="比对清单、分年度和文档"
    )
    args = p.parse_args()
    if args.check_report:
        from .checks import check_report

        return check_report()
    save = None
    if args.export:
        save = (HERE / args.export).resolve()
        if save.parent != HERE or save.exists():
            p.error("仅可使用当前研究下尚不存在的目录")
    if args.work:
        return work(args.work, save, args.appendix, args.correlation)
    TMP.mkdir(exist_ok=True)
    start = monotonic()
    with TemporaryDirectory(prefix="auction_check_", dir=TMP) as folder:
        env = dict(
            os.environ,
            NUMBA_NUM_THREADS="10",
            OPENBLAS_NUM_THREADS="1",
            OMP_NUM_THREADS="4",
            MKL_NUM_THREADS="1",
            NUMBA_CACHE_DIR=str(Path(folder) / "nb"),
        )
        subprocess.run(
            [
                sys.executable,
                "-B",
                "-X",
                "utf8",
                "-u",
                "-m",
                __package__,
                "--work",
                folder,
                *(["--appendix"] if args.appendix else []),
                *(["--correlation"] if args.correlation else []),
                *(["--export", str(save)] if save else []),
            ],
            cwd=BASE,
            env=env,
            check=True,
        )
    print(f"复算完成，临时目录已释放。共 {monotonic() - start:.1f} 秒。")


if __name__ == "__main__":
    main()
