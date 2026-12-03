# -*- coding: utf-8 -*-
"""策略快照导出器的结构测试（2026-11-14）。"""
import hashlib
from pathlib import Path

from config import strategy as S
from quant.flow.moneyflow import OUTFLOW_TH_PCT
from scripts.export_strategy import SOURCE_FILES, _embed_client_snapshot, build_snapshot


def test_snapshot_shape():
    snap = build_snapshot()
    assert snap["schema"] == 1
    assert snap["headline"]
    assert snap["layers"], "至少一条策略层"
    ids = [x["id"] for x in snap["layers"]]
    assert len(ids) == len(set(ids)), "层 id 必须唯一"
    assert all(x["status"] in {"live", "fallback", "disabled", "research"} for x in snap["layers"])
    assert all(x.get("rules") for x in snap["layers"]), "每层至少一条可核对规则"
    assert snap["not_live"], "未启用/研究方向不能为空"


def test_snapshot_constants_match_single_source():
    snap = build_snapshot()
    c = snap["constants"]
    assert c["MAX_POS"] == S.MAX_POS
    assert c["DAILY_TOP_N"] == S.DAILY_TOP_N
    assert c["SHORT_HOLD_DAYS"] == S.SHORT_HOLD_DAYS
    assert c["POSITION_MODE"] == S.POSITION_MODE
    assert c["OUTFLOW_TH_PCT"] == OUTFLOW_TH_PCT
    assert c["THEME_GATE_MIN_LIMIT"] == S.THEME_GATE_MIN_LIMIT
    assert c["MAX_MOM20_PCT"] == S.MAX_MOM20_PCT


def test_snapshot_sources_are_hashed_and_exist():
    snap = build_snapshot()
    assert len(snap["sources"]) == len(SOURCE_FILES)
    root = snap["root"]
    for src in snap["sources"]:
        p = Path(root) / src["path"]
        assert p.exists(), src["path"]
        assert len(src["sha1"]) == 40
        assert src["sha1"] == hashlib.sha1(p.read_bytes()).hexdigest()
        assert src["bytes"] == p.stat().st_size


def test_snapshot_model_features():
    snap = build_snapshot()
    assert snap["model"]["n_features"] == 13
    assert len(snap["model"]["features"]) == 13
    assert "dist20" in snap["model"]["features"]


def test_client_snapshot_embedding(tmp_path):
    client = tmp_path / "client.js"
    client.write_text("// === STRATEGY_SNAPSHOT_BEGIN\nconst STRATEGY_SNAPSHOT = {};\n// === STRATEGY_SNAPSHOT_END ===\n", encoding="utf-8")
    _embed_client_snapshot(client, build_snapshot())
    text = client.read_text(encoding="utf-8")
    assert "STRATEGY_SNAPSHOT_BEGIN" in text
    assert "STRATEGY_SNAPSHOT_END" in text
    assert "const STRATEGY_SNAPSHOT = {" in text
