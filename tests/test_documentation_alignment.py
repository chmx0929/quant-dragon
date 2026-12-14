"""离线核对项目入口、对外说明和回测基准日期，不推送或写业务数据。"""
from collections import Counter
from datetime import datetime
import json
from pathlib import Path
import pickle
import re

import pytest

from config import roles_online, v7
from engine import v7_layers
from engine.v7_feishu_rows import _bench_by_year

ROOT = Path(__file__).resolve().parents[1]


def _read(name):
    return (ROOT / name).read_text(encoding="utf-8")


def test_current_entry_points_follow_config():
    status = _read("docs/STATUS.md")
    effective = datetime.strptime(v7.RULE_EFFECTIVE_DATE, "%Y%m%d").date().isoformat()
    for name in ("AGENTS.md", "README.md", ".workbuddy/memory/MEMORY.md", "docs/STATUS.md"):
        doc = _read(name)
        assert f"`{v7.RULE_PROFILE}`" in doc and effective in doc, name
        if name != "AGENTS.md":
            assert re.search(r"\]\((?:\.\./)*AGENTS\.md\)", doc), name
    assert v7.params_snapshot()["sha256"] in status
    assert roles_online.params_snapshot()["sha256"] in status


def test_schedule_table_uses_configured_times_and_commands():
    rows = re.findall(r"^\| [^|]+ \| ([^|]+) \| `(scripts/[^`]+)` \|", _read("docs/STATUS.md"), re.M)
    expected = [(task["time"].removeprefix("工作日 "), task["cmd"]) for task in v7.SCHEDULE]
    assert Counter(rows) == Counter(expected)
    for name in ("AGENTS.md", ".workbuddy/memory/MEMORY.md", "docs/STATUS.md"):
        assert f"{len(expected)} 项" in _read(name)


@pytest.mark.parametrize("version", [v7, roles_online])
def test_same_strategy_text_in_docs_panel_and_sheet(tmp_path, monkeypatch, version):
    from scripts import export_panel_v7, feishu_v7_record

    monkeypatch.setattr(export_panel_v7, "DATA", tmp_path)
    export_panel_v7.write_schemes(version.RULE_EFFECTIVE_DATE)
    panel = json.loads((tmp_path / "quantbox_schemes.json").read_text(encoding="utf-8"))
    assert panel["rule_profile"] == version.RULE_PROFILE
    assert panel["rule_effective_date"] == version.RULE_EFFECTIVE_DATE
    schemes = {s["key"]: s["desc"] for s in panel["schemes"]}
    rows = feishu_v7_record.strategy_rows()
    layers = v7_layers._layers()
    for layer in layers:
        assert [layer[k] for k in ("layer", "buy", "sell", "buy_why", "sell_why")] in rows
    for name in ("README.md", "docs/V7_STRATEGY.md"):
        assert v7_layers.markdown().strip() in _read(name)
    layers_eff = v7_layers._layers(version.RULE_EFFECTIVE_DATE)
    market, sector, concept, stock = layers_eff[-4:]
    for layer in (market, stock):
        assert layer["buy"] in schemes["v7_breakout"]
    assert sector["buy"] in schemes["v7_sector"]
    assert concept["buy"] in schemes["v7_concept"]
    for layer in (market, sector, stock):
        assert layer["sell"] in schemes["v7_exit"]


def test_benchmark_uses_exact_replay_interval(tmp_path):
    cache = tmp_path / "data/index/sse_daily.pkl"
    cache.parent.mkdir(parents=True)
    prices = {"20241231": 50, "20250102": 100, "20251231": 110, "20261204": 99,
              "20261211": 121, "20270104": 130}
    cache.write_bytes(pickle.dumps({k: {"close": v} for k, v in prices.items()}))
    actual = _bench_by_year(tmp_path, "20261204", "20250102")
    assert actual == pytest.approx({"2025": 10, "2026": -10})
    assert not _bench_by_year(tmp_path, "20261203", "20250102")
    assert not _bench_by_year(tmp_path, "20261204", "20250101")


@pytest.mark.parametrize("position", [False, True, None])
def test_regime_panel_follows_market_break_switch(position, monkeypatch):
    from scripts.export_panel_v7 import _market_text

    monkeypatch.setattr(v7, "DISABLE_SELL_RULES", "market_break")
    trade, note = _market_text(position)
    assert "清仓" not in trade and "不触发卖出" in note
    assert f"> {v7.SENT_HOLD_MAX}" in note
    monkeypatch.setattr(v7, "DISABLE_SELL_RULES", "")
    assert ("清仓条件触发" in _market_text(position)[0]) is (position is False)
