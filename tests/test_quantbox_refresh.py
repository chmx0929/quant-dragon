import json
import sys
from pathlib import Path
from subprocess import CompletedProcess

import pytest
from filelock import FileLock

from scripts import quantbox_refresh as refresh


@pytest.fixture
def panel(tmp_path, monkeypatch):
    monkeypatch.setattr(refresh, "DATA", tmp_path)
    monkeypatch.setattr(refresh, "STATUS", tmp_path / "refresh_status.json")
    monkeypatch.setattr(refresh, "LOCK", tmp_path / "refresh.lock")
    monkeypatch.setattr(sys, "argv", ["quantbox_refresh.py", "--ack-start"])
    return tmp_path / "quantbox_schemes.json"


@pytest.mark.parametrize(("snapshot", "expected_engine", "exporters"), [
    (None, "v7-local", ["export_panel_v7.py"]),
    ({"engine": "v7-local", "schemes": []}, "v7-local", ["export_panel_v7.py"]),
])
def test_snapshot_selects_exporters(panel, snapshot, expected_engine, exporters, monkeypatch, capsys):
    if snapshot is not None:
        panel.write_text(json.dumps(snapshot), encoding="utf-8")
    called = []

    def record(command, **kwargs):
        called.append(Path(command[-1]).name)
        return CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr(refresh.subprocess, "run", record)
    assert refresh.main() == 0
    assert json.loads(capsys.readouterr().out) == {"started": True, "engine": expected_engine}
    assert called == exporters
    status = json.loads(refresh.STATUS.read_text(encoding="utf-8"))
    assert status["state"] == "done" and status["engine"] == expected_engine


def test_contender_leaves_owner_status_intact(panel, capsys):
    refresh.STATUS.write_text('{"state":"running","step":"v7_panel"}', encoding="utf-8")
    original = refresh.STATUS.read_bytes()
    with FileLock(str(refresh.LOCK)):
        assert refresh.main() == 3
    assert json.loads(capsys.readouterr().out) == {"already_running": True}
    assert refresh.STATUS.read_bytes() == original


def test_unknown_snapshot_fails_before_launch(panel, capsys):
    original = '{"engine":"future-engine","schemes":[]}'
    panel.write_text(original, encoding="utf-8")
    assert refresh.main() == 1
    assert "future-engine" in json.loads(capsys.readouterr().out)["error"]
    assert json.loads(refresh.STATUS.read_text(encoding="utf-8"))["state"] == "failed"
    assert panel.read_text(encoding="utf-8") == original


@pytest.mark.parametrize("snapshot", [{"schemes": {}}, {"engine": "legacy", "schemes": {}}])
def test_retired_snapshot_never_runs_old_jobs(panel, snapshot, monkeypatch, capsys):
    panel.write_text(json.dumps(snapshot), encoding="utf-8")
    original = panel.read_bytes()
    monkeypatch.setattr(refresh.subprocess, "run", lambda *a, **kw: pytest.fail("unexpected launch"))
    assert refresh.main() == 1
    assert "legacy" in json.loads(capsys.readouterr().out)["error"]
    assert panel.read_bytes() == original
    assert json.loads(refresh.STATUS.read_text(encoding="utf-8"))["state"] == "failed"
