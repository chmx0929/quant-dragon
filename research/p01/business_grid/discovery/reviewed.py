"""仅把复核后的词义、财报、同行序位与同群表放进新实验目录。"""

import argparse
from contextlib import contextmanager
from importlib import import_module
import sys
from unittest.mock import patch

import pandas as pd

from . import semantic, lagged, gross, gross_sweep as gs, bridge, link_check
from .common import table, dump, digest
from ..settings import require

DIR = semantic.DIR
DEST = DIR / "gross"


def reference():
    path = DEST / "fixed"
    if (path / "summary.csv").is_file():
        return
    origin = gross.DIR / "fixed"
    hashes = {}
    for key in ("orders.parquet", "accounts.parquet", "summary.csv"):
        loc = origin / key
        obj = (
            pd.read_parquet(loc)
            if key.endswith("parquet")
            else pd.read_csv(loc, float_precision="round_trip")
        )
        obj = obj[obj.algo.eq("online")].reset_index(drop=True)
        require(len(obj) > 0, "缺少原始线上对照")
        hashes[key] = digest(loc)
        table(path / key, obj)
    dump(path / "original.json", hashes)


@contextmanager
def use():
    reference()
    activate = gs.activate

    def redirected(*args, **kw):
        if len(args) < 3:
            kw.setdefault("folder", DEST)
        return activate(*args, **kw)

    with (
        semantic.use(),
        patch.object(lagged, "ROOT", DIR),
        patch.object(gross, "ROOT", DIR),
        patch.object(gross, "DIR", DEST),
        patch.object(bridge, "DIR", DEST / "bridge"),
        patch.object(link_check, "DIR", DEST / "proof"),
        patch.object(gs, "activate", redirected),
    ):
        yield


def main():
    dest = sys.argv.pop(1)
    entry = import_module("." + dest, __package__)
    if dest in ("prior_features", "prior_grid", "prior_input"):
        with semantic.use():
            entry.main()
        return
    with use():
        if dest == "mentions":
            with patch.object(entry, "ROOT", DIR):
                entry.main()
        elif dest == "gross_sweep":
            parser = argparse.ArgumentParser()
            parser.add_argument("--kind", default="lagged")
            parser.add_argument("--modes", nargs="+", default=list(bridge.MODES))
            parser.add_argument("--pool", default="all")
            parser.add_argument("--batch", type=int, default=128)
            parser.add_argument("--limit", type=int, default=0)
            gs.run(parser.parse_args())
        else:
            entry.main()


if __name__ == "__main__":
    main()
