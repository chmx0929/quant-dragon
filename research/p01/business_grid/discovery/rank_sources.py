"""出具改变概念定义后的全部 576 个历史拟单、成交及退出索引。"""

import json
from unittest.mock import patch
from time import perf_counter
import numpy as np
import pandas as pd
from . import (
    allocations,
    confirm_menu as cm,
    continuity_variants as cv,
    deny_menus,
    month_links as ml,
    rank_focus as rf,
    specific_backtest as sb,
)
from .common import init, table, dump, digest
from ..settings import require

DIR = rf.DIR.parent / "interventions"
SOURCES = ("layers", "all", "denial", "specificity")


def prepare():
    collected = []
    original = allocations.series

    def record(b):
        collected.append((b.picks, b.sold))
        return original(b)

    def capture(b, now, past, out, item, label, anchor):
        require(
            len(collected) == 3 and np.array_equal(b.picks, collected[2][0]),
            "三份记录有误",
        )
        positions = [collected[i] for i in (0, 2, 1)]
        collected.clear()
        out.mkdir(parents=True, exist_ok=True)
        src = out / "series.npz"
        np.savez_compressed(
            src,
            picks=np.stack([v[0] for v in positions]),
            sold=np.stack([v[1] for v in positions]),
        )
        x = pd.DataFrame([dict(id=item, label=label, sha=digest(src))])
        table(out / "summary.csv", x)
        return x

    with (
        patch.object(cv, "DIR", DIR / "source"),
        patch.object(allocations, "series", record),
        patch.object(cv, "capture", capture),
    ):
        cv.layers(0)


def get(method, i):
    if method == "layers":
        path = DIR / "source/layers" / str(i)
        report = json.loads((path / "audit.json").read_bytes())
        file = path / "series.npz"
        require(
            digest(path / "summary.csv") == report["files"]["summary.csv"]
            and digest(file) == pd.read_csv(path / "summary.csv").sha.iat[0],
            "层对照来源有变动",
        )
        tag = report["label"]
        files = [file]
    elif method == "specificity":
        path = sb.DIR / str(i)
        report = json.loads((path / "completed.json").read_bytes())
        file = path / "series.npz"
        require(digest(file) == report["files"]["series.npz"], "独特性观察有变动")
        tag = report["label"]
        files = [file]
    elif method in ("denial", "all"):
        root = cm.folder("all") if method == "all" else deny_menus.DIR
        profiles = [ml.context(root, j, i) for j in range(1, 4)]
        tag = profiles[0][0]
        require(
            all(
                tag == label and np.array_equal(key, profiles[0][1])
                for label, key, data in profiles
            ),
            "标签变化",
        )
        return tag, [(data["picks"], data["sold"]) for _, _, data in profiles]
    else:
        raise ValueError(method)
    with np.load(files[0]) as f:
        picks = f["picks"]
        sold = f["sold"]
        require(
            len(picks) == len(sold) == 3 and picks.shape == sold.shape, "方法维度错误"
        )
        return tag, list(zip(picks, sold, strict=True))


def checksum(positions):
    from hashlib import sha256

    h = sha256()
    for pair in positions:
        for x in pair:
            h.update(np.ascontiguousarray(x, dtype="<i4").tobytes())
    return h.hexdigest()


def main():
    init()
    timer = perf_counter()
    prepare()
    rows = []
    for method, n in zip(SOURCES, (16, 43, 19, 38), strict=True):
        for i in range(n):
            label, data = get(method, i)
            rows.append(dict(category=method, trial=i, label=label, sha=checksum(data)))
        print(method, n, round(perf_counter() - timer, 1), flush=True)
    specs = pd.DataFrame(rows)
    require(specs[specs.trial == 0].sha.nunique() == 1, "底层结果未复现")
    table(DIR / "source/list.csv", specs)
    dump(
        DIR / "source/audit.json",
        dict(
            unique=specs.sha.nunique(),
            files={"list.csv": digest(DIR / "source/list.csv")},
        ),
    )


if __name__ == "__main__":
    main()
