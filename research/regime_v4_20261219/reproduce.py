"""离线复算。本目录与项目原件均只读。只在新建临时目录内重建所有结果，逐个文件比对。"""

from __future__ import annotations

from pathlib import Path
from time import monotonic
import hashlib
import os
import runpy
import subprocess
import sys
import tempfile
from . import panel


STEPS = "inputs baseline development refine learning cross families switching census lock validation revisit nested proof stress sensitivity uncertainty timing counterfactual transfer signal_audit rawcheck execution attribution continuity evidence mechanism opportunities crossfit occupancy adaptive_risk fragility shadow_check actions".split()
FROZEN = {"locked.json", "locked.sha256", "maintenance.json"}
PIN = "d743f333e9e39566c5007fca2071e0b91226e34894633fe4cb260d697a43592c"


def normalized(path):
    return path.read_text(encoding="utf8").encode()


def stage(step, workspace):
    root = Path(workspace).resolve()
    if (
        step not in STEPS
        or root.parent != panel.ROOT / "tmp"
        or not root.name.startswith("regime_check_")
    ):
        raise ValueError("未知步骤或临时目录")
    panel.CACHE = root / "intermediate"
    panel.OUT = root / "results"
    assert hashlib.sha256(normalized(panel.OUT / "locked.json")).hexdigest() == PIN
    sys.argv = [step]
    runpy.run_module(f"{__package__}.{step}", run_name="__main__")


def check_result(folder):
    expected = {p.name for p in panel.OUT.glob("*.csv")} | FROZEN
    observed = {p.name for p in folder.iterdir()}
    assert expected == observed, expected ^ observed
    differs = []
    for name in sorted(expected):
        a = normalized(panel.OUT / name)
        b = normalized(folder / name)
        if a != b:
            differs.append(name)
            for i, (x, y) in enumerate(zip(a.splitlines(), b.splitlines()), start=1):
                if x != y:
                    print(name, "差异行", i, x[:140], y[:140])
                    break
    if differs:
        raise RuntimeError(f"与归档结果不同 {differs}")
    print(f"{len(expected) - len(FROZEN)} 张表与 {len(FROZEN)} 份封存记录全部一致。")


def main():
    if sys.flags.optimize:
        raise RuntimeError("不能关闭 assert 核对")
    if sys.argv[1:]:
        if len(sys.argv) != 4 or sys.argv[1] != "--internal":
            raise ValueError("请从项目根目录无参数执行")
        stage(sys.argv[2], sys.argv[3])
        return
    from .lock import read_lock

    read_lock()
    temp = panel.ROOT / "tmp"
    temp.mkdir(exist_ok=True)
    started = monotonic()
    with tempfile.TemporaryDirectory(dir=temp, prefix="regime_check_") as name:
        workspace = Path(name)
        result = workspace / "results"
        result.mkdir()
        for filename in FROZEN:
            (result / filename).write_bytes(normalized(panel.OUT / filename))
        env = dict(
            os.environ,
            OPENBLAS_NUM_THREADS="1",
            MKL_NUM_THREADS="1",
            NUMBA_NUM_THREADS="8",
            OMP_NUM_THREADS="4",
            NUMBA_CACHE_DIR=str(workspace / "nb"),
            PYTHONDONTWRITEBYTECODE="1",
            PYTHONIOENCODING="utf-8",
            PYTHONUTF8="1",
        )
        for i, step in enumerate(STEPS, 1):
            print(
                f"{monotonic() - started:6.1f}s  {i}/{len(STEPS)}  {step}", flush=True
            )
            command = [
                sys.executable,
                "-B",
                "-u",
                "-X",
                "utf8",
                "-m",
                f"{__package__}.reproduce",
                "--internal",
                step,
                name,
            ]
            job = subprocess.run(
                command,
                cwd=panel.ROOT,
                env=env,
                encoding="utf8",
                errors="replace",
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
            )
            if job.returncode:
                print(job.stdout[-3500:])
                raise RuntimeError(f"复现失败 {step}, {job.returncode}")
        check_result(result)
    print(f"历时 {monotonic() - started:.1f} 秒")


if __name__ == "__main__":
    main()
