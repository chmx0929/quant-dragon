"""补充检验独立开临时缓存，子进程结束后再释放只读行情映射。"""

import os
from pathlib import Path
from tempfile import TemporaryDirectory


def run(module, folder, build):
    """在新进程中清空所有研究缓存后再读，默认只与补充结果比较。"""
    import subprocess
    import sys

    src = Path(__file__).resolve().parent
    tmp = src.parents[1] / "tmp"
    tmp.mkdir(exist_ok=True)
    out = src / folder
    if (module, folder) not in (("simpler", "simple"), ("joint", "joint")):
        raise ValueError("未知补充检验")
    if not __debug__:
        raise ValueError("不可关闭校验")
    if sys.argv[1:] in ([], ["--export"]):
        with TemporaryDirectory(dir=tmp, prefix="auction_check_") as f:
            work = Path(f).resolve(strict=True)
            assert work.parent == tmp.resolve()
            subprocess.run(
                [
                    sys.executable,
                    "-B",
                    "-u",
                    "-m",
                    __package__ + "." + module,
                    "--worker",
                    str(work),
                    *sys.argv[1:],
                ],
                check=True,
            )
        return
    assert sys.argv[1] == "--worker" and len(sys.argv) in (3, 4)
    work = Path(sys.argv[2]).resolve(strict=True)
    assert (
        work.parent == tmp.resolve()
        and work.name.startswith("auction_check_")
        and not any(work.iterdir())
    )
    os.environ.update(
        NUMBA_CACHE_DIR=str(work / "nb"),
        NUMBA_NUM_THREADS="4",
        OPENBLAS_NUM_THREADS="1",
        MKL_NUM_THREADS="1",
    )
    for d in ("shared", "regime", "nb"):
        (work / d).mkdir()
    from research.auction_v4_20261219.reproduce import stage

    stage("inputs", work)
    frames = build()
    write = sys.argv[3:] == ["--export"]
    if write:
        out.mkdir()
    else:
        assert {p.name for p in out.iterdir()} == {k + ".csv" for k in frames}
    for name, df in frames.items():
        dest = out / (name + ".csv")
        content = df.to_csv(index=False, lineterminator="\n", float_format="%.12g")
        if write:
            with dest.open("x", encoding="utf-8-sig", newline="") as fd:
                fd.write(content)
        else:
            assert dest.read_text(encoding="utf-8-sig") == content
        print(name, len(df), "已导出" if write else "一致")
