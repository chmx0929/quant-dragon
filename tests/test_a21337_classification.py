# -*- coding: utf-8 -*-
"""A21337 分类层原型测试。"""
import pytest

from scripts.a21337_classification import ETF_FALLBACK, FUTURES, label_group


def test_group_label_votes_and_alignment():
    members = {
        "A": {"concepts": ["CPO"], "etf": "通信设备ETF", "futures": "", "industry": "通信"},
        "B": {"concepts": ["CPO"], "etf": "通信设备ETF", "futures": "", "industry": "通信"},
        "C": {"concepts": ["光模块"], "etf": "通信设备ETF", "futures": "", "industry": "通信"},
    }
    out = label_group(members, {}, {}, {}, {})
    assert out["primary_type"] == "ETF"
    assert out["primary_name"] == "通信设备ETF"
    assert out["etf_support"] == 3
    assert out["class_name"].startswith("ETF:通信设备ETF")
    assert "概念:CPO" in out["class_name"]
    assert out["aligned_members"] == 3
    assert out["aligned_ratio"] == 1.0


def test_label_group_falls_back_to_industry():
    members = {"A": {"concepts": [], "etf": "", "futures": "", "industry": "综合"}}
    out = label_group(members, {}, {}, {}, {})
    assert out["primary_type"] == "行业"
    assert out["class_name"] == "行业:综合"
    assert out["aligned_ratio"] == 1.0


def test_business_only_etf_and_futures_names():
    vals = set(ETF_FALLBACK.values())
    assert "518880.SH" not in vals
    assert "510300.SH" not in vals
    assert "159919.SZ" not in vals
    assert ETF_FALLBACK["黄金"] == "512400.SH"
    assert FUTURES["黄金"] == "沪金"
    assert FUTURES["纺织"] == "棉花/棉纱"


def test_classification_covers_all_base_stocks():
    from pathlib import Path
    path = Path("artifacts/p01_business_replacement_20261215/discovery/reviewed/gross/strict/forward/20261216/links.json")
    if not path.exists():
        pytest.skip("本地缺少 12/16 forward 产物")
    from scripts.a21337_classification import build
    data = build("20261216")
    s = data["summary"]
    assert s["base_stocks"] == 3048
    assert s["coverage_all_stocks"] is True
    assert s["groups"] == 635
    assert s["wave_groups"] == 620
    assert s["singleton_groups"] == 15
    assert len(data["stocks"]) == 3048
    assert all(v["group"] and v["class_name"] for v in data["stocks"].values())
