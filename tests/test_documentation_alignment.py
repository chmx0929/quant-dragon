"""离线核对 A21337 同群限价文档、生成表及 P01 历史层表，不推送或写业务数据。"""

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
        assert a21337.FINGERPRINT in doc and "{{FINGERPRINT}}" not in doc
        if name != "AGENTS.md":
            assert re.search(r"\]\((?:../)*AGENTS\.md\)", doc), name
    assert "同群" in _read("README.md")
    assert "桥接首日" in _read("docs/STATUS.md")
    assert (ROOT / "archive/p01_peer_12_4_19_20261216/README.md").exists()


def test_a21337_entry_and_external_schedule_are_separate():
    status = _read("docs/STATUS.md")
    harness = _read("docs/A21337_HARNESS.md")
    assert "active" in status and "active" in harness
    assert "scripts/a21337.py" in harness
    assert "由用户" in status and "由用户" in harness
    assert "p01-peer-12-4-19-final" in _read("README.md")


def test_p01_archive_keeps_original_strategy_text():
    from scripts import feishu_v7_record

    rows = feishu_v7_record.strategy_rows()
    for layer in v7_layers._layers():
        assert [
            layer[k] for k in ("layer", "buy", "sell", "buy_why", "sell_why")
        ] in rows
    assert v7_layers.markdown().strip() in _read(
        "archive/p01_peer_12_4_19_20261216/docs/V7_STRATEGY.md"
    )
    assert roles_online.RULE_PROFILE == "p01_peer_12_4_19"
    assert a21337.STATUS == "active"


def test_strategy_tables_and_release_spec_match():
    from scripts import gen_strategy_tables as tables

    for path in tables.TARGETS:
        assert tables._block() in path.read_text(encoding="utf8")
    spec = _read("docs/A21337_STRATEGY.md")
    assert "高相关领涨" in spec and "平台突破" in spec and "收盘位置 >65%" in spec
    assert "收盘位置 >60%" not in spec
