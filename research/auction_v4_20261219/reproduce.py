"""从空缓存和空结果目录重算，按文件内容核对。除临时目录外只读，不覆盖研究原件。"""

from __future__ import annotations
import hashlib
import os
from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic

from research.regime_v4_20261219 import panel

HERE = Path(__file__).resolve().parent
STEPS = "inputs select evaluate verify cohort transfer minutes calls study overnight neighborhood tranches peers guarded stability penetration uncertainty outages fallback exposure activity local balance breadth style feedback range_fit range_check resilience drivers confidence portable partial_fit partial_check rebuild departure refresh exit_peers overlap proxy risk reoffer single single_stress single_confidence paper_check challenge cadence weight".split()


def digest(path):
    return hashlib.sha256(path.read_text(encoding="utf-8").encode()).hexdigest()


def stage(step, work):
    root = Path(work).resolve(strict=True)
    if (
        step not in STEPS
        or root.parent != panel.ROOT / "tmp"
        or not root.name.startswith("auction_check_")
    ):
        raise ValueError("内部临时路径或步骤不符")
    panel.CACHE = root / "shared"
    panel.OUT = root / "regime"
    if step == "inputs":
        from research.regime_v4_20261219 import inputs

        assert inputs.CACHE == panel.CACHE
        for early in (False, True):
            inputs.build(early)
        return
    from . import config

    config.OUT = root / "results"
    assert config.inputs.CACHE == panel.CACHE and config.OUT != HERE / "results"
    sys.argv = [step]
    runpy.run_module(f"{__package__}.{step}", run_name="__main__")


def compare(folder):
    saved = HERE / "results"
    expect = {
        f.name for f in saved.iterdir() if f.is_file() and f.suffix in (".csv", ".json")
    }
    received = {f.name for f in folder.iterdir() if f.is_file()}
    if expect != received:
        print("缺少", sorted(expect - received), "多出", sorted(received - expect))
    errors = []
    for name in sorted(expect & received):
        left = saved / name
        right = folder / name
        if digest(left) != digest(right):
            errors.append(name)
            lines = zip(
                left.read_text(encoding="utf-8").splitlines(),
                right.read_text(encoding="utf-8").splitlines(),
            )
            for i, (v, w) in enumerate(lines, 1):
                if v != w:
                    print(name, "首个不同行", i, v[:180], w[:180], flush=True)
                    break
    if errors or expect != received:
        raise RuntimeError(
            f"复算差异 {errors}，请先核查环境与原始输入，不能用新结果覆盖历史"
        )
    print(f"{len(received)} 份结果均与研究原件一致。", flush=True)


def main():
    if not __debug__:
        raise RuntimeError("须启用断言")
    if sys.argv[1:]:
        if len(sys.argv) != 4 or sys.argv[1] != "--internal":
            raise ValueError("从项目根目录无参数运行")
        return stage(sys.argv[2], sys.argv[3])
    tmp = panel.ROOT / "tmp"
    tmp.mkdir(exist_ok=True)
    start = monotonic()
    with TemporaryDirectory(dir=tmp, prefix="auction_check_") as folder:
        work = Path(folder).resolve(strict=True)
        assert work.parent == tmp.resolve() and work.name.startswith("auction_check_")
        for part in ("results", "shared", "regime", "nb"):
            (work / part).mkdir()
        env = dict(
            os.environ,
            PYTHONUTF8="1",
            PYTHONDONTWRITEBYTECODE="1",
            PYTHONIOENCODING="utf-8",
            OPENBLAS_NUM_THREADS="1",
            OMP_NUM_THREADS="4",
            MKL_NUM_THREADS="1",
            NUMBA_NUM_THREADS="8",
            NUMBA_CACHE_DIR=str(work / "nb"),
        )
        for i, mod in enumerate(STEPS, 1):
            print(f"{monotonic() - start:6.1f}s  {i}/{len(STEPS)} {mod}", flush=True)
            cmd = [
                sys.executable,
                "-B",
                "-u",
                "-m",
                f"{__package__}.reproduce",
                "--internal",
                mod,
                str(work),
            ]
            proc = subprocess.run(
                cmd,
                cwd=panel.ROOT,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            if proc.returncode:
                print(proc.stdout[-3500:], flush=True)
                raise RuntimeError(f"{mod} 执行失败 {proc.returncode}")
        compare(work / "results")
        # 最后三步自行核对 challenge 下的附加表。不要把它们当作旧计划中预先留出的验证。
        print("换股、信号密度、风险配平的 9 份附加表逐项一致。", flush=True)
    print(f"用时 {monotonic() - start:.1f} 秒，临时目录已回收。")


if __name__ == "__main__":
    main()
