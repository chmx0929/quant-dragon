"""固定本轮日历、行情指纹与统一双边费率。写入只发生在独立结果目录。"""

from __future__ import annotations

from pathlib import Path
from math import sqrt

from config import v7
from config.fees import round_trip_pct
from research.subjective.corelab import common as frozen

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
# 初次观察与校核分目录保留。当前库按用户的严格类别清单，不让第二次筛选覆盖第一轮证据。
OUT = ROOT / "artifacts/role_lab_20261213/verified"
DATA = ROOT / "data"
START, TRAIN, SCREEN, END = "20220104", "20241231", "20251231", "20261204"
SHORT = "20260923"
COST = round(round_trip_pct(1_000_000), 8) / 100
SIDE = sqrt(1 - COST)
POOLS = ("peer", "theme")
PERIODS = {
    "train": (START, TRAIN),
    "screen": ("20250101", SCREEN),
    "review": ("20260101", END),
    "full": (START, END),
    "short": (SHORT, END),
}
read, save, digest = frozen.read, frozen.save, frozen.digest
PRICE_HASH = "841fcd18de52259e3734aab0670525980ba7e4c0558ef22c5b26a3b1e1c26490"


def panel(until=SCREEN):
    if until > END or not v7.research_allowed(until, "tuning")[0]:
        raise ValueError("不在本轮研究范围内")
    if read(frozen.OUT / "prices.json")["npz_sha256"] != PRICE_HASH:
        raise ValueError("价格输入已经变化")
    if abs(COST - 0.0036908) > 1e-12:
        raise ValueError("费用口径已经变化，请重新登记研究版本")
    return frozen.load_panel(until)


def window(p, start=START, end=END):
    if end > END or end > p.days[-1]:
        raise ValueError("未覆盖所需区间")
    i, j, _ = frozen.period(p.days, start, end)
    return i, j
