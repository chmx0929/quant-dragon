"""在独立空目录重建研究输入，取 GH45 对照需要的字段。仅供离线测试。"""

from __future__ import annotations

import os
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]


def extract(out):
    import numpy as np
    from research.rotation_v4_20261220 import inputs
    from research.renewal_v4_20261220 import common
    from research.ladder_v4_20261220 import market
    from research.regime_v4_20261219 import panel

    data, env = inputs.rebuild()
    src = common.strict(data)
    tape = src.t
    raw = inputs.inputs.load(False)
    frame = src.macro
    stats = market.flow(panel.restore(False))
    assert np.array_equal(frame.day, stats.index)
    arr = {
        "calendar": tape.day,
        "macro": frame[
            [
                "sse",
                "sse_1",
                "advance",
                "drop_share",
                "above20",
                "board",
                "up",
                "down",
                "count",
                "broken",
                "score",
                "market_vol",
            ]
        ].values,
        "flows": stats[
            [
                "layers",
                "pool",
                "excess",
                "observed",
                "z",
                "touch",
                "adv",
                "hurt",
                "upper",
            ]
        ].values,
        "m1": 100 * src.feed.m[:, 1],
        "m7": 100 * src.feed.m[:, 7],
        "calm": tape.calm,
        "skip": tape.skip,
        "cut": src.cut,
        "budget": tape.budget[0, :2, :].T,
        "signals": np.where(tape.code >= 0, src.names[tape.code], ""),
        "leg": tape.leg,
        "atr": src.feed.atr,
        "amount": raw.features[
            np.abs(np.where(tape.leg == 0, raw.ids[:, 0], raw.ids[:, 1])), 7
        ],
        "rank": src.factors.amount.to_numpy(),
        "gate": env.a.meta.gate.to_numpy(),
        "old": env.a.meta.old.to_numpy(),
    }
    # 只取机会前 10 日与后 16 日，用于波幅、估值和成交。不同日重叠时行情必须相同。
    near = np.arange(-9, 17)
    i = np.flatnonzero((tape.code >= 0) & (tape.day >= 20230410))
    arr["bars"] = tape.bars[
        np.minimum(len(tape.day) - 1, i[:, None] + near[None, :]),
        tape.code[i, None],
        :13,
    ]
    arr["signals_at"] = i
    np.savez_compressed(out, **arr)


def rebuild(out):
    root = ROOT / "tmp"
    root.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="auction_check_gh45_", dir=root) as work:
        folder = Path(work)
        for sub in ("shared", "regime", "nb"):
            (folder / sub).mkdir()
        os.environ.update(
            NUMBA_CACHE_DIR=str(folder / "nb"),
            OPENBLAS_NUM_THREADS="1",
            MKL_NUM_THREADS="1",
        )
        from research.auction_v4_20261219.reproduce import stage

        stage("inputs", folder)
        extract(out)


if __name__ == "__main__":
    import sys

    target = Path(sys.argv[1]).resolve()
    if (
        (ROOT / "tmp") not in target.parents
        or target.exists()
        or target.suffix != ".npz"
    ):
        raise ValueError("限用 tmp 下全新 .npz")
    rebuild(target)
