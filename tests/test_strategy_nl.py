# -*- coding: utf-8 -*-
"""自然语言策略解析器单测（不联网；_chat 打桩）。"""
import json

import pytest

import scripts.parse_strategy_nl as P


def test_extract_json_fenced():
    fence = chr(96) * 3
    text = fence + "json\n" + json.dumps({"conditions": {"top_n": 2}}) + "\n" + fence
    assert P._extract_json(text)["conditions"]["top_n"] == 2


def test_parse_with_fake_llm(monkeypatch):
    payload = {
        "conditions": {"universe": "main", "max_mom20": 15, "min_vol_ratio": 1.5,
                       "top_n": 3, "hold_days": 5, "stop_pct": 8, "start": "20250101"},
        "interpretation": "主板放量低吸",
        "warnings": ["假设 max_mom20=15"],
        "confidence": 0.9,
    }
    monkeypatch.setattr(P, "_chat", lambda messages: json.dumps(payload))
    r = P.parse("主板放量低吸，最多 3 只，持有 5 天，止损 8%", "screen")
    assert r["ok"] is True
    assert r["conditions"]["universe"] == "main"
    assert r["conditions"]["top_n"] == 3
    assert "start" not in r["conditions"], "screen 模式必须去掉日期"
    assert r["confidence"] == 0.9


def test_parse_warns_unknown_fields(monkeypatch):
    payload = {"conditions": {"top_n": 2, "magic": 1}, "warnings": [], "confidence": 0.5}
    monkeypatch.setattr(P, "_chat", lambda messages: json.dumps(payload))
    r = P.parse("随便选两只", "backtest")
    assert r["conditions"]["top_n"] == 2
    assert any("magic" in w for w in r["warnings"])


def test_parse_rejects_empty():
    with pytest.raises(ValueError):
        P.parse("", "backtest")


def test_parse_signal_strategy(monkeypatch):
    payload = {
        "strategy_type": "signal",
        "signal": {"volume_pattern": True, "kdj_macd": True, "cross_window": 2,
                   "resonance": "any", "hold_days": 2, "min_history_days": 60},
        "conditions": {"universe": "main", "exclude_st": True, "exclude_limit_up": True},
        "warnings": ["共振按任一处理"],
        "confidence": 0.9,
    }
    monkeypatch.setattr(P, "_chat", lambda messages: json.dumps(payload))
    r = P.parse("KDJ金叉+MACD金叉，间隔2日，量能2<1<3，持有2天", "backtest")
    assert r["strategy_type"] == "signal"
    assert r["signal"]["cross_window"] == 2
    assert r["signal"]["min_history_days"] == 60
    assert r["conditions"]["universe"] == "main"
