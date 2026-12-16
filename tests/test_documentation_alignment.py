"""离线核对 A21337 迁移文档、归档与历史层表，不推送或写业务数据。"""
import json
import re
from pathlib import Path

from config import a21337, roles_online
from engine import v7_layers

ROOT = Path(__file__).resolve().parents[1]


def _read(name):
    return (ROOT / name).read_text(encoding="utf-8")


def test_a21337_entry_points_follow_config():
    for name in ("AGENTS.md", "README.md", "docs/STATUS.md"):
        doc = _read(name)
        assert a21337.RULE_PROFILE in doc
        if name != "AGENTS.md":
            assert re.search(r"\]\((?:../)*AGENTS\.md\)", doc), name
    assert "生产引擎尚未完成" in _read("README.md")
    assert "paused" in _read("docs/STATUS.md")
    assert (ROOT / "archive/p01_peer_12_4_19_20261216/README.md").exists()


def test_a21337_schedule_docs_are_paused():
    status = _read("docs/STATUS.md")
    harness = _read("docs/A21337_HARNESS.md")
    assert "paused" in status and "paused" in harness
    assert "scripts/a21337.py" in harness
    assert "验收前不得恢复" in status
    assert "p01-peer-12-4-19-final" in _read("README.md")


def test_p01_archive_keeps_original_strategy_text():
    from scripts import feishu_v7_record

    rows = feishu_v7_record.strategy_rows()
    for layer in v7_layers._layers():
        assert [layer[k] for k in ("layer", "buy", "sell", "buy_why", "sell_why")] in rows
    assert v7_layers.markdown().strip() in _read("archive/p01_peer_12_4_19_20261216/docs/V7_STRATEGY.md")
    assert roles_online.RULE_PROFILE == "p01_peer_12_4_19"
    assert a21337.STATUS == "production_pending"
