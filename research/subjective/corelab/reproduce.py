"""独立临时目录从原始资料再算。逐文件比较字节指纹，不就地刷新正式结果。"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

from .census import evidence
from .common import OUT, digest, save

# 每一步在全新的解释器中先把产物根设为本次独占的临时目录，之后才允许导入研究模块。
CHILD = """
import sys
from pathlib import Path
from research.subjective import core_data
scratch,phase,threads=sys.argv[1:]
core_data.OUT=Path(scratch)
if phase=="prices":
    sys.argv=["core_data"]
    core_data.main()
else:
    from research.subjective.corelab import __main__,common
    if common.OUT!=core_data.OUT:
        raise RuntimeError("隔离目录没有生效")
    sys.argv=["corelab",phase,"--threads",threads]
    __main__.main()
"""

PHASES = (
    "prices",
    "develop",
    "check",
    "screen",
    "review",
    "census",
    "rank",
    "waves",
    "wave_check",
    "pooled",
    "robust",
    "stability",
    "waiting",
    "walk",
    "export",
)


def reproduce(threads=8):
    evidence()
    env = dict(
        os.environ,
        OPENBLAS_NUM_THREADS="1",
        MKL_NUM_THREADS="1",
        OMP_NUM_THREADS="1",
        PYTHONUTF8="1",
    )
    base = OUT.resolve()
    with tempfile.TemporaryDirectory(
        dir=base.parent, prefix="corelab_validation_"
    ) as root:
        folder = Path(root).resolve()
        if folder.parent != base.parent or folder == base:
            raise ValueError("临时目录须与正式回放隔离")
        hashes = {}
        for phase in PHASES:
            print("独立重算", phase, flush=True)
            subprocess.run(
                [sys.executable, "-u", "-c", CHILD, str(folder), phase, str(threads)],
                cwd=Path(__file__).resolve().parents[3],
                env=env,
                check=True,
            )
            for other in sorted(folder.rglob("*")):
                key = other.relative_to(folder).as_posix()
                if not other.is_file() or key in hashes:
                    continue
                hashes[key] = digest(other)
                if not (base / key).is_file() or hashes[key] != digest(base / key):
                    raise ValueError(f"独立重算指纹不一致 {phase} {key}")
        for key, expected in hashes.items():
            if expected != digest(folder / key) or expected != digest(base / key):
                raise ValueError("验证期间产物发生变化 " + key)
        for key in (
            "prices.npz",
            "frozen.json",
            "review.json",
            "comparison.parquet",
            "wave_comparison.parquet",
            "pooled.csv",
        ):
            if key not in hashes:
                raise ValueError("重算缺少关键产物 " + key)
        save(
            base / "reproduction.json",
            dict(phases=PHASES, threads=threads, count=len(hashes), files=hashes),
        )
        print("独立重算文件一致", len(hashes), flush=True)
