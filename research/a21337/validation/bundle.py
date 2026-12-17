"""Create a private read-only review packet and validate it in a clean directory."""

from __future__ import annotations

import argparse
from hashlib import sha256
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from . import verify_records as audit

ROOT = audit.ROOT
NAME = "A21337_limit_v3_review_20261217.zip"
DEST = ROOT / "artifacts/a21337_validation_20261217" / NAME
HERE = Path("research/a21337/validation")
NOTE = """# A21337 限价版复核材料

2026-12-17 上海开盘前的内部留档。规则 a21337_limit_v3，参数指纹 81cfd6ee071b992a。

1. 整包解压后用浏览器打开 [交互回放](docs/A21337_REVIEW.html)。不用联网。查看各空仓起点、日末回撤、年度和逐笔数据。
2. 阅读 [研究结论和局限](docs/A21337_VALIDATION.md)、[买卖规则](docs/A21337_STRATEGY.md)、[运行边界](docs/A21337_PRODUCTION.md) 和 [研究复现](research/a21337/validation/README.md)。统计表在 research/a21337/validation/records/。
3. 从解压后的根目录用 Python 3.12 或更新版本执行下面的两条本地命令。它们只需标准库，核对代码、参数、决策摘要、回放中的交易和净值及报告表格。不要更改文件的换行符。

    python -B -S -m research.a21337.validation.verify_records
    python -B -S -m research.a21337.validation.tables --check

本包仅供本人复核，含策略源文件、工作簿标识、公司风险起点及标签词典。请勿公开或直接用作部署目录。没有访问令牌、用户账户、正式日计划、逐日行情源文件、训练权重和完整研究缓存。其余工程链接需回原仓库查看。不要在解压目录执行 run、push 或 sync。

各段是既往多次选参后的模拟。较新的直接开盘竞价区间只有 31 笔平仓，早期有亏损。累计收益和回撤未计成本、容量及整手限制。未证明未来盈利或真实成交。独立目录复核旨在检查记录一致性，不能恢复当时所有原始数据及到达时间。

SHA256SUMS.txt 列出本包文件的 SHA-256 摘要。摘要和本地清单用于检测意外改动，不构成独立数字签名。压缩条目使用固定归档时间，研究实际时间依决策记录及研究文档。
"""


def inputs():
    audit.verify()
    manifest = audit.read("manifest.json")
    chosen = audit.read("decisions.json")
    paths = {
        Path(file)
        for group in (
            manifest["execution"],
            chosen["frozen"]["sources"],
            chosen["incumbent"]["sources"],
        )
        for file in group
    }
    paths.update(HERE / "records" / k for k in (*manifest["records"], "manifest.json"))
    paths.update(
        Path("config/a21337_data") / (name + ".json")
        for name in chosen["deployed"]["seeds"]
    )
    paths.update(
        Path("docs") / f
        for f in (
            "A21337_REVIEW.html",
            "A21337_VALIDATION.md",
            "A21337_STRATEGY.md",
            "A21337_PRODUCTION.md",
            "A21337_HARNESS.md",
            "A21337_FEISHU.md",
            "STATUS.md",
        )
    )
    paths.update(
        HERE / f
        for f in (
            "__init__.py",
            "tables.py",
            "bundle.py",
            "ORDER_EVIDENCE.md",
            "README.md",
            "DIAGNOSTICS.md",
            "DISCLOSURE_AUDIT.md",
            "EVIDENCE_RULES.md",
            "HISTORICAL_RISK.md",
            "IDENTITY.md",
            "OTHER_ISSUERS.md",
            "UNLOCK_AUDIT.md",
        )
    )
    paths.add(Path("research/__init__.py"))
    paths.add(Path(".gitattributes"))
    result = {"README.md": NOTE.encode("utf8")}
    for p in sorted(paths):
        legal = (
            p.parts[0] in ("docs", "online", "engine", "research")
            or p.as_posix()
            in (".gitattributes", "scripts/a21337.py", "config/a21337.py")
            or p.parent == Path("config/a21337_data")
        )
        if (
            not legal
            or ".." in p.parts
            or not (ROOT / p).resolve().is_relative_to(ROOT)
        ):
            raise ValueError(p)
        if (
            p.suffix not in (".json", ".py", ".md", ".html", ".csv")
            and p.name != ".gitattributes"
        ):
            raise ValueError(p)
        data = (ROOT / p).read_bytes()
        if re.search(
            rb"""(?i)(?:token|api_key|password|app_secret)\s*[:=]\s*["'][a-z0-9_.-]{10,}""",
            data,
        ):
            raise ValueError("Possible credential in " + str(p))
        result[p.as_posix()] = data
    result["SHA256SUMS.txt"] = "".join(
        f"{sha256(data).hexdigest()}  {key}\n" for key, data in sorted(result.items())
    ).encode("utf8")
    return result


def verify(path, contents):
    with TemporaryDirectory(prefix="a21337_review_") as tmp:
        folder = Path(tmp).resolve()
        with ZipFile(path) as archive:
            if archive.namelist() != sorted(contents) or archive.testzip():
                raise ValueError("Unexpected archive structure")
            for name, expected in contents.items():
                if archive.read(name) != expected:
                    raise ValueError(name)
                target = folder / name
                if not target.resolve().is_relative_to(folder):
                    raise ValueError(name)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(expected)
        minimal = {
            key: os.environ[key]
            for key in ("SystemRoot", "WINDIR", "TEMP", "TMP")
            if key in os.environ
        }
        for args in (("verify_records",), ("tables", "--check")):
            command = [
                sys.executable,
                "-E",
                "-B",
                "-S",
                "-X",
                "utf8",
                "-m",
                "research.a21337.validation." + args[0],
                *args[1:],
            ]
            subprocess.run(command, cwd=folder, env=minimal, check=True, timeout=30)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    opt = parser.parse_args()
    files = inputs()
    if opt.check:
        verify(DEST, files)
    else:
        DEST.parent.mkdir(parents=True, exist_ok=True)
        temp = DEST.with_suffix(".zip.part")
        with ZipFile(temp, mode="w") as archive:
            for name, contents in sorted(files.items()):
                info = ZipInfo(name)
                info.create_system = 3
                info.external_attr = 0o100644 << 16
                archive.writestr(
                    info, contents, compress_type=ZIP_DEFLATED, compresslevel=9
                )
        verify(temp, files)
        temp.replace(DEST)
    print(
        len(files),
        DEST.name,
        DEST.stat().st_size,
        sha256(DEST.read_bytes()).hexdigest(),
    )


if __name__ == "__main__":
    main()
