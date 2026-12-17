"""验证两个业务入口、调度兼容性和只读对照。禁止调用实际任务。"""

from importlib import import_module
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from config import a21337, v7
from research.registry import DIRECTIONS, ongoing
from scripts import COMMAND_PACKAGES, check_project_isolation


ROOT = Path(__file__).resolve().parents[1]
P01_MODULES = (
    "quant_v7",
    "pick_v7",
    "exit_v7",
    "check_sell_v7",
    "v7_reconcile",
    "v7_fill",
    "v7_shadow_account",
    "v7_shadow_daily",
)


@pytest.mark.parametrize("name", P01_MODULES)
def test_command_and_library_use_same_module(name):
    legacy = import_module("scripts." + name)
    current = import_module("online.p01." + name)
    assert legacy is current
    assert Path(current.__file__).parent == ROOT / "online/p01"
    if name != "v7_shadow_daily":
        assert current.ROOT == ROOT


def test_operational_files_remain_in_place():
    from online.p01 import (
        exit_v7,
        pick_v7,
        quant_v7,
        v7_fill,
        v7_reconcile,
        v7_shadow_daily,
    )

    assert quant_v7.param_drift() == []
    assert quant_v7.CACHE_DIR == pick_v7.CACHE_DIR == ROOT / "data/backtest/cache"
    assert quant_v7.LIVE_CACHE == ROOT / "data/backtest/cache/marketx_live.pkl"
    assert (
        exit_v7.IND
        == pick_v7.IND
        == v7_reconcile.IND
        == ROOT / "research/selection_lab/industry_map.pkl"
    )
    assert (
        quant_v7.POS_FILE
        == v7_reconcile.POS
        == v7_fill.POS
        == ROOT / "data/live/v7_positions.json"
    )
    assert v7_fill.FILLS == v7_reconcile.FILLS == ROOT / "data/live/v7_fills.jsonl"
    assert v7_shadow_daily.DIRECTORY == ROOT / "data/live/v7_shadow"
    assert quant_v7.funnel_path("20261211") == ROOT / "reports/v7_funnel_20261211.json"
    assert pick_v7.OUT == ROOT / "reports/pick_v7.json"
    assert quant_v7.EXIT_OUT == ROOT / "reports/exit_v7.json"


def test_tracking_remains_separate_and_keeps_old_commands():
    from research.blogger import blogger_common, weibo_intraday_scan
    from research.huimaqiang import huimaqiang_scan

    assert (
        weibo_intraday_scan.LEDGER
        == blogger_common.LEDGER
        == ROOT / "artifacts/weibo_kol/blogger_ledger.jsonl"
    )
    assert huimaqiang_scan.MINUTE_DIR == ROOT / "data/minute/by_stock"
    assert set(COMMAND_PACKAGES) == set(P01_MODULES) | {
        "weibo_intraday_scan",
        "blogger_common",
        "huimaqiang_scan",
    }
    for name, package in COMMAND_PACKAGES.items():
        assert import_module("scripts." + name) is import_module(package + "." + name)


def _offline_cli(tmp_path, *args):
    env = {
        **os.environ,
        "PYTHONUTF8": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONPATH": os.pathsep.join((str(ROOT), os.environ.get("PYTHONPATH", ""))),
    }
    return subprocess.run(
        [sys.executable, *args],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        timeout=30,
    ).stdout


def test_landing_commands_exclude_paper_tasks_and_retired_candidates(tmp_path):
    info = json.loads(_offline_cli(tmp_path, "-m", "online", "--json"))
    assert info["system"] == "A21337"
    assert info["profile"] == a21337.RULE_PROFILE == "a21337_limit_v3"
    assert info["sha256"] == a21337.FINGERPRINT
    assert info["commands"] == [
        "scripts/a21337.py run --harness", "scripts/a21337.py push --harness"
    ]
    default = json.loads(_offline_cli(tmp_path, "-m", "research", "--json"))
    all_entries = json.loads(
        _offline_cli(tmp_path, "-m", "research", "--all", "--json")
    )
    assert (
        [row["key"] for row in default]
        == [d.key for d in ongoing()]
        == ["concept_roles", "a21337"]
    )
    assert {row["key"] for row in all_entries} == {d.key for d in DIRECTIONS}
    assert {row["key"] for row in all_entries} - {row["key"] for row in default} == {
        "p01",
        "huimaqiang",
        "blogger",
        "discovery",
    }
    for row in all_entries:
        assert (ROOT / row["guide"]).is_file()
    assert not list(tmp_path.iterdir())


def test_schedule_compatibility_and_isolation(tmp_path):
    for args in (("-m", "online"), (str(ROOT / "scripts/a21337.py"),)):
        display = _offline_cli(tmp_path, *args, "schedule")
        assert "a21337_limit_v3" in display and "quant_v7" not in display
        assert "run --harness" in display and "push --harness" in display
    assert "已归档" in _offline_cli(tmp_path, str(ROOT / "scripts/quant_v7.py"), "schedule")
    assert v7.online_snapshot()["sha256"] == "5fd30d26240fba23"
    result = check_project_isolation.audit(offline=True)
    assert result["ok"], result["errors"]
    assert result["research_candidates"] == [d.key for d in ongoing()]
    assert not list(tmp_path.iterdir())


def test_reconcile_json_writes_report_but_leaves_account_unchanged(tmp_path):
    fills = tmp_path / "fills.jsonl"
    positions = tmp_path / "positions.json"
    report = tmp_path / "reconcile.json"
    fills.write_bytes(b"")
    sample = b'{"positions":[{"code":"600000.SH","shares":100,"entry":10}]}'
    positions.write_bytes(sample)
    result = _offline_cli(
        tmp_path,
        str(ROOT / "scripts/v7_reconcile.py"),
        "--json",
        "--fills",
        str(fills),
        "--positions",
        str(positions),
        "--out",
        str(report),
    )
    assert json.loads(result) == json.loads(report.read_bytes())
    assert json.loads(result)["status"] == "no_ledger"
    assert positions.read_bytes() == sample and fills.read_bytes() == b""


@pytest.mark.parametrize(
    "name", ["backtest_minute_v7", "optimize_touch_vwap", "core_pool_methods"]
)
def test_minute_replay_keeps_original_files(name):
    current = import_module("research.concept_roles.intraday." + name)
    assert current is import_module("research.theme_intraday.scripts." + name)
    assert current.HISTORY == ROOT / "research/theme_intraday"
    assert callable(current.main)


def test_registry_covers_dashboard_without_splitting_concept_roles():
    from research.dashboard.model import GROUPS

    grouped = [key for entry in DIRECTIONS for key in entry.groups]
    assert len(grouped) == len(set(grouped))
    assert set(grouped) == set(GROUPS) - {"p01", "archive"}
    assert next(d.groups for d in DIRECTIONS if d.key == "concept_roles") == (
        "core",
        "theme",
    )


def test_script_scan_uses_current_tree():
    from scripts.gen_scripts_index import _iter_py_files

    files = {p.relative_to(ROOT) for p in _iter_py_files()}
    assert Path("online/p01/quant_v7.py") in files
    assert Path("research/concept_roles/compare.py") in files
    assert not {p.parts[0] for p in files} & {
        "data",
        "reports",
        "archive",
        ".archive",
        "artifacts",
    }


def test_script_index_counts_match_token_boundaries():
    from scripts.gen_scripts_index import _reference_counts, _tok_hits

    package = "__init__"
    names = {package, "probe17", "helper_23", "工具", "example-alt"}
    tokens = {
        "probe17x probe17 比较probe17.py",
        "helper_23/helper_23.py something_helper_23",
        "工具/工具.py example-alt.py",
        package,
        "research/" + package + ".py",
        package + ".py",
    }
    counts = _reference_counts(tokens, names)
    assert all(counts[stem] == _tok_hits(tokens, stem) for stem in names)
    assert counts[package] == 0
    assert counts["probe17"] == counts["helper_23"] == counts["工具"] == 2
    assert counts["example-alt"] == 1
    for prefix in ("scripts.", "scripts/", "scripts\\"):
        assert _reference_counts({prefix + package}, names)[package] == 1
    assert _reference_counts(None, names)[package] == 0


def test_script_index_diff_identifies_changes_after_long_common_prefix():
    from scripts.gen_scripts_index import _diff_lines

    head = "identical" * 30
    original = head + "alpha"
    revision = head + "beta"
    difference, = _diff_lines(original, revision)
    assert "alpha" in difference and "beta" in difference
