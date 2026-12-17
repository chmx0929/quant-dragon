# -*- coding: utf-8 -*-
"""同群分类 2022–2026 回测结论回归。"""

import json
from pathlib import Path

import pytest

P = Path("data/live/a21337/group_backtest/account_2022_2026.json")


def test_group_backtest_result_not_pass():
    if not P.exists():
        pytest.skip("本地缺少回测结果")
    d = json.loads(P.read_text(encoding="utf-8"))
    base = {r["begin"]: r for r in d["baseline"]}
    grp = {r["begin"]: r for r in d["group"]}
    assert base[2022]["n"] == 68 and base[2022]["w"] == 54
    assert abs(base[2022]["equity"] - 94.40552990139265) < 1e-6
    assert grp[2022]["n"] == 68 and grp[2022]["w"] == 36
    assert abs(grp[2022]["equity"] - 2.7445062021353492) < 1e-6
    assert grp[2022]["equity"] < base[2022]["equity"]
    assert grp[2022]["dd"] > base[2022]["dd"]
    assert d["group_selection_events"] == 160
    assert d["group_selection_mapped_days"] == 125
