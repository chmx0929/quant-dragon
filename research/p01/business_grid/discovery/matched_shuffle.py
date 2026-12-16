"""在同一日和相同风险资格的前提下，再限制置换股票所属行业和近五日价格路径。"""

from unittest.mock import patch
import json
import sys
import numpy as np
from . import industry_test, month_shuffle as ms
from .common import digest, dump
from ..settings import require

BASE = ms.features
MODES = ("industry", "returns", "joint")


def groups(q, v, mode, sector):
    columns = [q.t.to_numpy(), v.stages]
    if mode in ("industry", "joint"):
        # 当日行业不可识别时不再互换。
        columns.append(np.where(sector >= 0, sector, -q.j.to_numpy() - 1))
    if mode in ("returns", "joint"):
        for name, step in [("r1", 2.0), ("r5", 5.0)]:
            raw = q[name].to_numpy()
            columns.append(
                np.where(
                    np.isfinite(raw), np.floor(raw / step), 1000 + q.j.to_numpy()
                ).astype(np.int32)
            )
    matrix = np.column_stack(columns)
    order = np.lexsort(matrix.T[::-1]).astype(np.int32)
    edges = np.diff(matrix[order], axis=0).any(axis=1)
    return order, np.r_[0, np.flatnonzero(edges) + 1, len(order)].astype(np.int32)


def features(b, q, rules):
    v = BASE(b, q, rules)
    mode = ms.DIR.name
    root = industry_test.DIR
    path = root / "series.npz"
    require(
        digest(path) == json.loads((root / "coverage.json").read_bytes())["source"],
        "行业映射版本错误",
    )
    with np.load(path) as src:
        sector = src["groups"][q.t, q.j]
    v.order, v.bounds = groups(q, v, mode, sector)
    ids = ms.permute(len(q), v.order, v.bounds, ms.SEED + 1)
    if mode != "returns":
        require(np.array_equal(sector, sector[ids]), "跨行业")
    if mode != "industry":
        for name, step in [("r1", 2.0), ("r5", 5.0)]:
            raw = q[name].to_numpy()
            require(np.nanmax(np.abs(raw - raw[ids])) <= step + 1.0e-6, "回报跨度超限")
    z = (v.stages & 2) > 0
    sizes = np.diff(v.bounds)
    summary = dict(
        mode=mode,
        groups=len(sizes),
        n=len(ids),
        eligible=int(z.sum()),
        missing=int((sector < 0).sum()),
        single=int((sizes == 1).sum()),
        typical_moves=int(((ids != np.arange(len(q))) & z).sum()),
        reclassified=int(((v.k != v.k[ids]) & z).sum()),
        seed=ms.SEED,
    )
    ms.DIR.mkdir(exist_ok=True, parents=True)
    dump(ms.DIR / "coverage.json", summary)
    print("coverage", summary, flush=True)
    return v


def main():
    mode = sys.argv.pop(1)
    require(mode in MODES, "未知分组")
    folder = ms.DIR / mode
    with patch.object(ms, "features", features), patch.object(ms, "DIR", folder):
        ms.main()


if __name__ == "__main__":
    main()
