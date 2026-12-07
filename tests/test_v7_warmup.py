import pickle
from pathlib import Path

import numpy as np
import pytest

from research.rebuild.topdown_v9 import market_window


def _calendar(n=400):
    return [f"2022{i:04d}" if i < 32 else f"2023{i-31:04d}" for i in range(n)]


def test_legacy_warmup_starts_evaluation_at_range_start():
    days = [f"{2022 + i // 12:04d}{i % 12 + 1:02d}{1:02d}" for i in range(300)]
    out, evaluation, first = market_window(days, days[0], days[-1], "legacy")
    assert out[0] == days[0] and evaluation == 0 and first == 30


def test_live_warmup_without_prehistory_defers_first_signal():
    days = [f"{2022 + i // 12:04d}{i % 12 + 1:02d}{1:02d}" for i in range(300)]
    out, evaluation, first = market_window(days, days[0], days[-1], "live")
    assert out[0] == days[0] and evaluation == 0
    assert first == 251, "无前置历史时必须等足 252 个交易日，不能提前评价"
