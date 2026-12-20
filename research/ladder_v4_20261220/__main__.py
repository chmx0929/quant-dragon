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
    "common",
    "deals_groups",
    "expanded_groups",
    "expanded_pre",
    "gate_test",
    "likelihood",
    "market",
    "month_drop",
    "near",
    "once",
    "other_accounts",
    "predictions",
    "prices_pre",
    "restart",
    "risk_groups",
    "risk_pre",
    "risk_reselect",
    "thin",
    "training_days",
}
PIN = {
    "EXPANSION.md": "68b0724e6d3192faa17f494e4967d35ae5b5839921254f9940aee762a66e7c5e",
    "PLAN.md": "565b8d4c095fdd04ded7b7bde208476b35f096393b22027eeaefe807be82c458",
    "POST_PLAN.md": "2df985c590563b4112a933d86338a887a5efeae4cc6f07ea062dba0f5cb996c7",
    "PRICE_PLAN.md": "fc9d78ba593023484411df7ff3c20966d4381f3ad198ab7c993b9ca92e038123",
    "REFORM.md": "1882cc07abce31fc9252c5ea4dcf3f7a07ef346aec90933f5e49753024424f2f",
    "ROBUST.md": "3ec73d65ecf88f72eb07cb8a72c274d6b7dba232dd5d901db33b5a589103f709",
    "SEARCH.md": "bd7267efe31ff018a6a5b3447ce3cb21a02edc39ceef410b940a14fadb9f0e11",
    "TRANSFER.md": "198d04943369aa60c4c47612f68ae30327e2dc087ded80440caf128f2cf1b1b6",
}


def research():
    """复算全部登记观察。交叉对照必须通过后才序列化。"""
    import numpy as np
    import pandas as pd
    from threadpoolctl import threadpool_limits
    from research.regime_v4_20261219 import panel
    from . import (
        clock,
        comparisons,
        inference,
        market,
        minutes,
        orders,
        reform,
        robust,
        search,
        sensitivity,
        transfer,
    )
    from .signals import Universe, G

    for name, want in PIN.items():
        actual = (HERE / name).read_bytes().replace(b"\r\n", b"\n")
        assert hashlib.sha256(actual).hexdigest() == want, name
    print("按日收盘构造成熟股五项统计，交叉核对涨停、炸板名单", flush=True)
    p = panel.restore(False)
    u = Universe(market.flow(p, overrides=market.events(p, False)))
    print("按封存的时间窗、指标和仓位范围训练及比较", flush=True)
    out, picks, specs, calendar, matrix = search.search(u)
    q = search.recover(u, specs)
    assert list(map(len, matrix)) == [34564, 20160, 317520]
    for name, choice in picks.items():
        np.testing.assert_array_equal(choice[1][0].p, q[name][1][0].p)
        np.testing.assert_array_equal(choice[1][1], q[name][1][1])
    print("还原三组基准、逐年账户、早期压力窗并独立核对市场时钟", flush=True)
    out.update(comparisons.basic(q, calendar))
    early = Universe(market.flow(panel.restore(True)), True)
    older, annual = comparisons.basic(search.recover(early, specs), {}, early=True)
    for key, source in [("annual", annual), ("periods", older)]:
        out[key] = pd.concat([out[key], source], ignore_index=True)
    out["reconcile"] = comparisons.reconcile(out)
    del early, older, annual, picks
    gc.collect()
    out.update(market=clock.timing(p, u, q), prefix=clock.prefix(u, q))
    print("补分钟穿价证据，回放逐笔、同日失效与晨核故障", flush=True)
    with minutes.supplement(p) as provider:
        out.update(comparisons.execution(q))
        out.update(reform.evidence(q, out["tickets"]))
        out.update(orders.run(u, q, out["depth"]))
        out.update(minute_sources=provider.coverage())
    del provider
    tickets = out["tickets"]
    assert tickets.loc[tickets.start.eq(G), "bars"].ge(1).all()
    out.update(outages=reform.outages(u, q), reform=reform.reform(p, u, q))
    print("共同邻域、换源和分步归因", flush=True)
    out.update(sensitivity.sources(u, q, panel=p))
    out.update(near=sensitivity.local(u), restart=sensitivity.reset(u, q))
    tests, avg, additional = robust.run(u, q, out)
    out.update(tests)
    print("以滞后揭示的非首名观察学习及迁移核验", flush=True)
    extras, learned, data = transfer.learn(p, u)
    out.update(learned)
    out.update(transfer.transfer(p, u, data, q))
    extra = {**extras, **avg}
    # 这些扩展检验只在有逐日市场面板的 2017 年后运行。
    more, year = comparisons.basic(extra, {}, summary_only=True)
    for key, table in [("annual", year), ("periods", more)]:
        out[key] = pd.concat([out[key], table], ignore_index=True)
    print("整月重抽样、多重搜索和随机化检验", flush=True)
    with threadpool_limits(limits=4, user_api="blas"):
        out.update(inference.run(u, {**q, **extra, **calendar}, matrix, additional))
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
            packed = name in PACKED or name == "component_days"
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
        "--parts", action="store_true", help="另行复核指标归因和 D2 对照"
    )
    args = parser.parse_args()
    export = None
    if args.export:
        export = (HERE / args.export).resolve()
        if export.parent != HERE or export.exists():
            raise ValueError("只允许新建当前研究下的独立文件夹")
    tmp = BASE / "tmp"
    tmp.mkdir(exist_ok=True)
    if args.work is not None:
        return worker(args.work, export, args.parts)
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
                *(["--parts"] if args.parts else []),
                *(["--export", str(export)] if export else []),
            ],
            cwd=BASE,
            check=True,
        )


def worker(work, export, parts):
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
        NUMBA_NUM_THREADS="6",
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
    if parts:
        from .parts import research as decompose

        report = decompose()
    else:
        report = research()
    files = archive(report)
    if export:
        export.mkdir()
        for filename, source in files.items():
            with (export / filename).open("xb") as fd:
                fd.write(source)
    else:
        check(files, HERE / "components" if parts else SAVED)
    print(
        f"{len(report)} 表，{sum(map(len, report.values())):,} 行，{'已另存' if export else '复算与原件一致'}。用时 {monotonic() - start:.1f} 秒。",
        flush=True,
    )


if __name__ == "__main__":
    main()
