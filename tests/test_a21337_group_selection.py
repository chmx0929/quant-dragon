# -*- coding: utf-8 -*-
"""同群分类选股实验：as-of 分组字段测试。"""
import numpy as np
import pandas as pd

from scripts.a21337_group_selection import asof_frame


def test_asof_group_replaces_group_fields_and_keeps_own_evidence():
    frame = pd.DataFrame({
        "t": [1, 1, 1],
        "j": [0, 1, 2],
        "r1": [1.0, 0.5, -1.0],
        "r3": [2.0, 1.0, -2.0],
        "r5": [5.0, 3.0, -4.0],
        "r10": [6.0, 4.0, -5.0],
        "r20": [8.0, 6.0, -6.0],
        "r60": [10.0, 9.0, -7.0],
        "price": [10.0, 10.0, 10.0],
        "ma5": [9.0, 9.0, 11.0],
        "ma7": [9.0, 9.0, 11.0],
        "ma10": [9.0, 9.0, 11.0],
        "ma20": [8.0, 8.0, 12.0],
        "ma60": [7.0, 7.0, 12.0],
        "high20": [11.0, 11.0, 9.0],
        "std20": [1.0, 1.0, 2.0],
        "sources": [1, 0, 2],
        "proof": [3, -1, 0],
    })
    waves = [{"wave": 7, "confirmed": 1, "members": [0, 1]}]
    out, gc = asof_frame(frame, waves, ["A", "B", "C"], ["20260101", "20260102"])
    # 0/1 同组；2 无波段 -> singleton
    assert out.loc[0, "k"] == out.loc[1, "k"]
    assert out.loc[0, "k"] != out.loc[2, "k"]
    assert out.loc[0, "same"] == 2
    assert out.loc[2, "same"] == 1
    assert out.loc[0, "companions"] == 1
    assert out.loc[2, "weak"] == 1.0
    gid = int(out.loc[0, "k"])
    assert np.isclose(gc["r1"][1, gid], 0.75)
    assert np.isclose(gc["r5"][1, gid], 4.0)
    # 本人证据字段保留，不被组级字段覆盖
    assert out.loc[0, "sources"] == 1 and out.loc[2, "sources"] == 2
    assert out.loc[0, "proof"] == 3 and out.loc[1, "proof"] == -1
    assert out.loc[0, "clear"] == 1.0 and out.loc[0, "agree"] == 1.0
