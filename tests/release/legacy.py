"""仅在本机归档包可用时，在临时目录核验原始 v3 证据。完全独立于 v4 运行。"""

from pathlib import Path
import hashlib
import json
from tempfile import TemporaryDirectory
from zipfile import ZipFile
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
HISTORY = ROOT / "archive/retired_20261217.zip"
EXPECTED = "bb13d65b54831ef432588ae8de59b5647e8b8ecacd9e39cd45d37da9f604bb3e"


def verify():
    if hashlib.sha256(HISTORY.read_bytes()).hexdigest() != EXPECTED:
        raise ValueError("旧版审计压缩包摘要不符，停止")
    with ZipFile(HISTORY) as z, TemporaryDirectory(prefix="quant_v3_readonly_") as t:
        dest = Path(t).resolve()
        files = json.loads(z.read("SHA256.json"))
        for name, expected in files.items():
            data = z.read(name)
            if hashlib.sha256(data).hexdigest() != expected:
                raise ValueError(name)
            if not (
                name.startswith(
                    (
                        "config/a21337",
                        "engine/a21337",
                        "online/",
                        "research/a21337/validation/",
                        "docs/A21337_",
                        "scripts/a21337",
                    )
                )
                or (name.startswith("research/a21337/") and name.endswith(".py"))
                or name == "research/__init__.py"
            ):
                continue
            target = (dest / name).resolve()
            if not target.is_relative_to(dest):
                raise ValueError(name)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        for module, extra in [("verify_records", []), ("tables", ["--check"])]:
            subprocess.run(
                [
                    sys.executable,
                    "-B",
                    "-E",
                    "-S",
                    "-X",
                    "utf8",
                    "-m",
                    "research.a21337.validation." + module,
                    *extra,
                ],
                cwd=dest,
                check=True,
            )
    print("original v3 evidence OK")


if __name__ == "__main__":
    verify()
