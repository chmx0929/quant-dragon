"""同群参数逐轴交叉。所有候选重新核查当日同波段的同概念同伴。"""

from itertools import product

from . import peers
from .settings import OUT, check

BOOK_GRID = list(product((60, 40, 80), (0.30, 0.25, 0.35), (30, 20, 40)))
AGES = (120, 60, 20)
TRIGGERS = list(product((4, 3, 5), (2, 1, 3), (0.6, 0.5, 0.7), (0.01, 0.005, 0.015)))
BUY = list(product((12, 0), range(4), (5.5, 4.5, 6.5), (9.5, 10.5), (3.0, 2.0, 4.0)))
SELL = list(product((5, 4, 6), (4, 3, 5)))
COLS = (
    "window",
    "corr",
    "width",
    "age",
    "strong_n",
    "weak_n",
    "share",
    "move",
    "pool",
    "rank",
    "low",
    "high",
    "gap",
    "trail",
    "hold",
)
DEST = OUT / "role_axes"


def get_book(p, base, spec):
    key = next((k for k, v in peers.BOOKS.items() if v[:3] == spec), None)
    if key is None:
        key = "axis_" + str(BOOK_GRID.index(spec))
        peers.BOOKS[key] = (*spec, 4, 2)
    return peers.waves_for(p, base, key)


def build():
    check()
    p, base = peers.load_panel()
    for i, spec in enumerate(BOOK_GRID):
        waves = get_book(p, base, spec)
        print(i, spec, len(waves), flush=True)


if __name__ == "__main__":
    build()
