"""同群、业务命名和交易互相隔离。"""

from types import SimpleNamespace

import numpy as np
import pytest

from config.a21337_labels import ETF_FALLBACK, FUTURES
from online.a21337 import labels, risk
from online.a21337.provider import InputError


def test_peer_voters_exclude_self_and_retain_contradictions():
    panel = SimpleNamespace(
        codes=np.array(list("ABCDE")),
        valid=np.array([True, False, False, False, False]),
        members=np.array([[1, 2, 3, 4]]),
    )
    stocks = {
        "A": [["中心"], ["基金"], ["棉花"]],
        "B": [["别名", "主题"], ["基金"], ["黄金"]],
        "C": [["别名", "主题"], ["基金"], ["铝"]],
        "D": [["其他"], ["基金"], ["沪铜"]],
        "E": [["中心"], [], []],
    }
    data = labels.describe(panel, stocks)["A"]
    assert data["peers"] == list("BCDE")
    assert data["etf"] == dict(name="基金", votes=3, match=True)
    assert data["concept"] == dict(name="主题", votes=2, match=False)
    assert data["commodity"] == dict(name="", votes=0, match=None)
    panel.members[0, 1] = 0
    with pytest.raises(InputError, match="本人"):
        labels.describe(panel, stocks)


def test_business_only_etf_and_futures_names():
    vals = set(ETF_FALLBACK.values())
    assert not vals.intersection({"518880.SH", "510300.SH", "159919.SZ"})
    assert ETF_FALLBACK["黄金"] == "512400.SH"
    assert FUTURES["黄金"] == "沪金"
    assert FUTURES["纺织"] == "棉花/棉纱"
    asset = risk.resource("labels")
    assert asset["catalog"] == 323
    terms = {item for row in asset["stocks"].values() for item in row[0]}
    assert len(terms) == 323
    assert not terms.intersection(
        {"西部大开发", "新疆振兴", "ST板块", "次新股", "沪股通", "摘帽"}
    )


def test_rare_label_breaks_tie_and_only_one_vote_is_insufficient():
    panel = SimpleNamespace(
        codes=np.array(list("ABCDE")),
        valid=[True, False, False, False, False],
        members=np.array([[1, 2, -1]]),
    )
    stocks = {k: [["AI", "端侧"], [], []] for k in "BC"}
    stocks["E"] = [["AI"], [], []]
    assert labels.describe(panel, stocks)["A"]["concept"]["name"] == "端侧"
    panel.members[0, 1] = -1
    assert not labels.describe(panel, stocks)["A"]["concept"]["name"]
