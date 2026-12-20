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
PIN = {
    "EDGE_PLAN.md": "0fc7fa2b366829cd46cca28a8f177dea162c4b667c1f7c545d5af60490afa435",
    "MULTIPLE.md": "a18f980491b48afd9772ccac3167066ecae1e900726d97f67eaea110ba64d4c4",
    "OUTSIDE.md": "38211514db5c6acaf8ea475a35ba0be3512bd65d5c89deaa6a5e9ee76498c11c",
    "PLAN.md": "c1a223c7e75bb263732b8812d4f4c666531baf0c39be880821d0ca8c2856f9b4",
    "STRESS_PLAN.md": "d653ba41c696cdfb49fd159fdbf760be2c6a0fb27a9293028fd28fbda9cc0eb5",
    "TRADEOFF.md": "01f19d0400e9de76bba27ac2186dd500272f6123cb83c41aa34c3edec4b77eff",
    "VALIDATION_PLAN.md": "0c5b068ef61098662677c05aa8e3d08c24ab6dd5dc1528b2f6fcd421126129f0",
}

PACKED = set(
    """edge_all price_groups fine mood_grid double signals nav clusters bridge_trades once rolling
    outages equal walk_ledger cluster_pairs daily_equal likelihood orders perturb stress_grid
    price_step envelope mood_summary shared_once constant edge_stats order_effects""".split()
)


def research():
    """原时间选择和成交压力选择各自封存。后续账户按同一参数编号重新从头回放。"""
    from unittest.mock import patch

    import numpy as np
    from threadpoolctl import threadpool_limits

    from research.ladder_v4_20261220 import minutes
    from research.regime_v4_20261219 import panel

    from . import (
        accounts,
        attribution,
        causal,
        defensive,
        designs,
        edge,
        execution,
        influence,
        multiple,
        sampling,
        selection,
        sensitivity,
    )

    for name, want in PIN.items():
        raw = (HERE / name).read_bytes().replace(b"\r\n", b"\n")
        assert hashlib.sha256(raw).hexdigest() == want, name
    report = {}

    def add(tables):
        assert not (tables.keys() & report.keys())
        report.update(tables)
        gc.collect()

    with threadpool_limits(limits=1, user_api="blas"):
        p = panel.restore(False)
        lab = designs.Lab.from_panel(p)
        out, index = selection.run(lab, lab.fixed())
        add(out)
        out, extra = defensive.run(p, lab, index)
        assert not (index.keys() & extra.keys())
        index.update(extra)
        add(out)
        print("对照原账户、日历切换和已封存成交。", flush=True)
        prior = designs.Lab.from_panel(panel.restore(True), True)
        q = accounts.use(lab, index)
        assert set(q) >= set(accounts.PRINCIPAL)
        add(accounts.annual(lab, q, accounts.use(prior, index)))
        del prior
        add(attribution.run(lab, q, index, report["trades"]))
        print("按日截断与逐行重建，边界和同风险比较。", flush=True)
        add(causal.run(p, lab, q, index))
        add(edge.expand(lab, index))
        add(edge.exposures(lab, q))
        add(
            dict(
                alignment=edge.alignment(lab, q, index),
                daily_equal=edge.daily_equal(lab, q),
            )
        )
        add(sensitivity.run(p, lab, index))
        print("逐次穿价核验、单仓路径和共同故障重播。", flush=True)
        with patch.object(minutes, "local", defensive.local_fast):
            add(execution.run(p, q))
            add(dict(walk_depth=execution.walk_depth(p, lab, q, report["depth"])))
        add(dict(outages=execution.outages(lab.u, q)))
        print("单笔、双笔、按股和按月份的成交影响。", flush=True)
        add(influence.removals(q))
        add(influence.head(q, report["trades"]))
        add(sampling.run(lab, q, index))
        print("穷举主网格共同季度符号。", flush=True)
        add(multiple.run(lab, q, index))
        # 对照两个搜索模块、候选账户和单独成交压力核验器，三者必须给出相同结果。
        for label, s in (
            ("Stable", designs.G),
            ("Main", designs.MAIN),
            ("Recent", designs.R),
        ):
            for k in accounts.PRINCIPAL:
                if k not in index:
                    continue
                rows = report["stress_grid"]
                rows = rows[(rows.window == label) & (rows.tag == k)]
                for row in rows.itertuples():
                    if row.mode == "five":
                        df = report["depth"]
                        actual = df[
                            (df.scene == "five") & (df.tag == k) & (df.start == s)
                        ]
                    else:
                        df = report["stress"]
                        actual = df[
                            (df["mode"] == row.mode) & (df.tag == k) & (df.start == s)
                        ]
                    assert len(actual) == 1
                    for field in ("n", "win", "gain", "dd"):
                        np.testing.assert_allclose(
                            actual[field].iat[0], getattr(row, field), atol=1.0e-10
                        )
    return report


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
            packed = name in PACKED or name == "filters"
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


def check(files, saved_at):
    names = {f.name for f in saved_at.iterdir() if f.is_file()}
    if names != set(files):
        raise ValueError(("文件列表不一致", sorted(names ^ set(files))))
    errors = []
    for k, data in files.items():
        disk = (saved_at / k).read_bytes()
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
    parser.add_argument(
        "--benchmark",
        action="store_true",
        help="单独复核三个起点同时胜过线上 v4 的候选",
    )
    parser.add_argument(
        "--check-report",
        action="store_true",
        help="快速比对年度报告、表格摘要与个别路径",
    )
    args = parser.parse_args()
    if args.check_report and (args.benchmark or args.export):
        parser.error("核对报告需单独运行")
    export = None
    if args.export:
        export = (HERE / args.export).resolve()
        if export.parent != HERE or export.exists():
            raise ValueError("只允许新建当前研究下的独立文件夹")
    tmp = BASE / "tmp"
    tmp.mkdir(exist_ok=True)
    if args.work is not None:
        return worker(args.work, export, args.benchmark, args.check_report)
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
                *(["--benchmark"] if args.benchmark else []),
                *(["--check-report"] if args.check_report else []),
                *(["--export", str(export)] if export else []),
            ],
            cwd=BASE,
            check=True,
        )


def worker(work, export, benchmark, check_report):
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
        NUMBA_NUM_THREADS="10",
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
    if check_report:
        from .checks import verify

        verify()
        return
    if benchmark:
        from .benchmark import research as run_benchmark

        report = run_benchmark()
    else:
        report = research()
    files = archive(report)
    if export:
        export.mkdir()
        for filename, source in files.items():
            with (export / filename).open("xb") as fd:
                fd.write(source)
    else:
        check(files, HERE / "benchmark_results" if benchmark else SAVED)
    print(
        f"{len(report)} 表，{sum(map(len, report.values())):,} 行，{'已另存' if export else '复算与原件一致'}。用时 {monotonic() - start:.1f} 秒。",
        flush=True,
    )


if __name__ == "__main__":
    main()
