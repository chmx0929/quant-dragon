"""离线复现入口。默认在全新的临时目录计算并逐表对照，不写回任何原始数据。"""

from __future__ import annotations

import argparse
import gc
import hashlib
import io
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

HERE = Path(__file__).resolve().parent
BASE = HERE.parents[1]
SAVED = HERE / "results"
PACKED = {
    "rolling",
    "faults",
    "other_daily",
    "executions",
    "aligned_trades",
    "aligned_gates",
    "nav",
    "market",
    "signals",
    "orders",
    "walk",
    "training",
    "other_summary",
    "adjacent",
    "subsets",
}


def research():
    from . import (
        accounts,
        anchored,
        clock_check,
        mechanism,
        multiple,
        nationwide,
        placebo,
        prices,
        siblings,
        smooth,
        tests_market,
    )

    def status(text):
        print(text, flush=True)

    status("复核原始日价、涨停名单、炸板与市场涨跌家数")
    raw = prices.prices()
    e, z = prices.data(raw)
    stock = nationwide.prepare_data()
    out = prices.diagnosis(e, z)
    gc.collect()
    status("重建账户、仓位、逐笔与年度指标")
    a, q = accounts.init()
    smooth.add(a, tests_market.options(a, q, z=z))
    policies = [*accounts.CORE, smooth.HALF, smooth.AVG, "half_R25", "half_steady"]
    trades, frames = accounts.compare(a, q, z, policies)
    out.update(frames)
    out.update(mechanism.analyze(a, q, z, e, trades))
    status("独立逐日喂入、报价前缀、预热差异和扩展训练")
    out.update(clock_check.check(a, q, e, z))
    out.update(anchored.train(a, q))
    out.update(prefix=anchored.prefix(a, q), warmup=anchored.warmup(a, q, z))
    status("重新计算原市场门、年龄口径和同日其他候选")
    out["breadth"] = stock.reset_index()
    out.update(nationwide.gate_review(a, q, z, stock, raw))
    out.update(siblings.study(a, q, z))
    status("复核报价、证据、阈值与仓位敏感性")
    out.update(tests_market.evaluation(a, q, z, e))
    tags = list(dict.fromkeys([*smooth.CHECK, *tests_market.ADV]))
    out.update(tests_market.execution(a, q, tags))
    out.update(smooth.study(a, q, z, e))
    out["sensitivity"] = smooth.detail(a, q, z, e)
    status("同年平移、候选匹配和历史多重选择校正")
    out["shift"] = placebo.placebo(a, q, z)
    out["blocks"] = placebo.intervals(q)
    out["multiple"] = multiple.adjust(a, q, z, e)
    assert PACKED.issubset(out)
    return out


def archive(tables):
    files = {}
    info = {}
    bundle = io.BytesIO()
    with ZipFile(bundle, "w") as store:
        for name, frame in sorted(tables.items()):
            assert not frame.empty and frame.columns.is_unique and name.isidentifier()
            val = frame.to_csv(
                index=False, float_format="%.12g", lineterminator="\n"
            ).encode("utf-8-sig")
            filename = name + ".csv"
            packed = name in PACKED
            if packed:
                z = ZipInfo(filename, date_time=(2026, 12, 20, 0, 0, 0))
                z.create_system = 0
                store.writestr(z, val, compress_type=ZIP_DEFLATED, compresslevel=9)
            else:
                files[filename] = val
            info[filename] = {
                "rows": len(frame),
                "sha256": hashlib.sha256(val).hexdigest(),
                "place": "detail.zip" if packed else ".",
            }
    files["detail.zip"] = bundle.getvalue()
    files["manifest.json"] = (
        json.dumps(info, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode()
    return files


def check(files):
    names = {f.name for f in SAVED.iterdir() if f.is_file()}
    if names != set(files):
        raise ValueError(("文件列表不一致", sorted(names ^ set(files))))
    errors = []
    for k, data in files.items():
        disk = (SAVED / k).read_bytes()
        if k.endswith(".zip"):
            # 跨压缩库版本只对照解压后的逐表原文。
            with (
                ZipFile(io.BytesIO(disk)) as saved,
                ZipFile(io.BytesIO(data)) as current,
            ):
                assert saved.namelist() == current.namelist()
                errors.extend(
                    [
                        name
                        for name in saved.namelist()
                        if saved.read(name) != current.read(name)
                    ]
                )
        elif disk.replace(b"\r\n", b"\n") != data:
            errors.append(k)
    if errors:
        raise ValueError(("发现差异，请核对源文件和环境", errors))


def main():
    if not __debug__:
        raise ValueError("不能关闭断言")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--export", type=Path, help="可选。保存到一个尚不存在的研究子目录。"
    )
    parser.add_argument("--work", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    export = None
    if args.export:
        export = (HERE / args.export).resolve()
        if export.parent != HERE or export.exists():
            raise ValueError("只允许新建当前研究下的独立文件夹")
    tmp = BASE / "tmp"
    tmp.mkdir(exist_ok=True)
    if args.work is not None:
        return worker(args.work, export)
    with TemporaryDirectory(dir=tmp, prefix="auction_check_") as folder:
        work = Path(folder).resolve(strict=True)
        assert work.parent == tmp.resolve() and work.name.startswith("auction_check_")
        # 独立进程退出会释放 Windows 的行情文件映射，即使断言失败也能正常清除临时目录。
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
                str(work),
                *(["--export", str(export)] if export else []),
            ],
            cwd=BASE,
            check=True,
        )


def worker(work, export):
    tmp = (BASE / "tmp").resolve()
    work = work.resolve(strict=True)
    assert (
        work.parent == tmp
        and work.name.startswith("auction_check_")
        and not any(work.iterdir())
    )
    start = monotonic()
    for name in ("shared", "regime", "nb"):
        (work / name).mkdir()
    os.environ.update(
        NUMBA_CACHE_DIR=str(work / "nb"),
        NUMBA_NUM_THREADS="4",
        OPENBLAS_NUM_THREADS="1",
        MKL_NUM_THREADS="1",
        OMP_NUM_THREADS="4",
    )
    from research.auction_v4_20261219.reproduce import stage

    stage("inputs", work)
    from research.auction_v4_20261219 import config

    assert (
        config.inputs.CACHE == work / "shared" and config.OUT == config.HERE / "results"
    )
    report = research()
    files = archive(report)
    if export:
        export.mkdir()
        for filename, source in files.items():
            with (export / filename).open("xb") as fd:
                fd.write(source)
    else:
        check(files)
    print(
        f"{len(report)} 表，{sum(map(len, report.values())):,} 行，{'已另存' if export else '复算与原件一致'}。用时 {monotonic() - start:.1f} 秒。",
        flush=True,
    )


if __name__ == "__main__":
    main()
