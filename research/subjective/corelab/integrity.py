"""只读核对本次固定研究。指纹发现事后改写，不构成第三方时间戳或未来业绩保证。"""

from __future__ import annotations

from pathlib import Path

from .census import evidence
from .common import OUT, PROTOCOL, digest, read, text_digest

INDEX = "result_manifest.json"


def manifest():
    root = Path(__file__).resolve().parent
    code = [
        *root.glob("*.py"),
        root / "dashboard.html",
        root / "reference.json",
        root.parent / "core_data.py",
    ]
    result = {}
    for p in sorted(OUT.rglob("*")):
        if (
            p.is_file()
            and p.name not in (INDEX, "query.csv")
            and p.suffix in (".parquet", ".csv", ".npz", ".json", ".html", ".md")
        ):
            result[p.relative_to(OUT).as_posix()] = digest(p)
    return dict(
        protocol=text_digest(PROTOCOL, crlf=True),
        source={
            p.relative_to(root.parent).as_posix(): text_digest(p) for p in sorted(code)
        },
        files=result,
    )


def changes(before, after):
    mismatches = []
    if before["protocol"] != after["protocol"]:
        mismatches.append("试验协议")
    for section in ("source", "files"):
        old, new = before[section], after[section]
        for key in sorted(set(old) | set(new)):
            if old.get(key) != new.get(key):
                mismatches.append(f"{section}/{key}")
    return mismatches


def validate(threads=1):
    """不写文件，不自动补采，不用当前行情重算历史。"""
    evidence()
    before = read(OUT / INDEX)
    now = manifest()
    reference = read(Path(__file__).with_name("reference.json"))
    if reference["protocol"] != now["protocol"]:
        raise ValueError("试验协议与原始登记不同")
    for path, sha in reference["files"].items():
        if now["files"].get(path) != sha:
            raise ValueError("与固定研究指纹不符 " + path)
    edited = changes(before, now)
    if edited:
        raise ValueError(
            "代码或归档与报告指纹不同，请先核对差异 " + ", ".join(edited[:20])
        )
    for name in ("census", "wave_files"):
        for path, item in read(OUT / (name + ".json"))["files"].items():
            if item["sha256"] != now["files"][path]:
                raise ValueError("网格分表发生变化 " + path)
    for filename, field in (("leaders", "source"), ("wave_leader", "grid")):
        grid = ("wave_" if filename == "wave_leader" else "") + "comparison.parquet"
        if read(OUT / (filename + ".json"))[field] != now["files"][grid]:
            raise ValueError("合表指纹不同 " + grid)
    if now["files"]["prices.npz"] != read(OUT / "prices.json")["npz_sha256"]:
        raise ValueError("价格底表指纹不同")
    print(
        "固定回放检查通过",
        len(now["source"]),
        "份源码及模板",
        len(now["files"]),
        "份研究文件",
    )
