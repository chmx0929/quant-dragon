"""在独立目录应用额外的立案、解禁窗口和开盘撤单。"""

import argparse
from unittest.mock import patch

from . import guarded, structural, strict
from .common import init
from ..settings import require


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("task", choices=("structural",))
    opts = cli.parse_args()
    init()
    require(strict.ROOT == guarded.PARENT, "须以 reviewed strict 运行")
    with guarded.active():
        if opts.task == "structural":
            with patch.object(structural, "FOLDER", guarded.DIR / "structural"):
                structural.main()


if __name__ == "__main__":
    main()
