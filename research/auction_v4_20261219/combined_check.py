"""最后一批交叉试验的复核入口。用空缓存从底层行情重建，不复用旧临时目录。"""

from __future__ import annotations

from tempfile import TemporaryDirectory
import os

from .reproduce import stage, panel


def main():
    if not __debug__:
        raise RuntimeError("需启用断言")
    root = panel.ROOT / "tmp"
    root.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=root, prefix="auction_check_") as tmp:
        from pathlib import Path

        work = Path(tmp).resolve(strict=True)
        assert work.parent == root.resolve() and work.name.startswith("auction_check_")
        for k in ["shared", "regime", "nb"]:
            (work / k).mkdir()
        os.environ["NUMBA_CACHE_DIR"] = str(work / "nb")
        stage("inputs", work)
        from . import combine, config

        assert config.inputs.CACHE == work / "shared"
        assert config.OUT == config.HERE / "results"
        combine.verify()
        from . import fills

        fills.verify()


if __name__ == "__main__":
    main()
