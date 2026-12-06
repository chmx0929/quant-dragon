import json
import pickle
from pathlib import Path
import subprocess
import sys

from config import v7
from scripts import screen_v7
from scripts.rebuild_tail30_cache import update_cache


def test_strategy_and_selected_form_signals_take_active_defaults():
    flags = {"strict": True, "use_breakout_default": True, "use_sector_default": True}
    form = screen_v7.conditions(flags)
    assert (form["pct_min"], form["vol_ratio_min"], form["sector_gate_pct"]) == (
        v7.PCT_B, v7.VOL_B, v7.MIN_SEC_RET5)
    overrides = screen_v7.conditions({**flags, "vol_ratio_min": 1.4, "sector_gate_pct": 0})
    assert (overrides["vol_ratio_min"], overrides["sector_gate_pct"]) == (1.4, 0)
    args = screen_v7.build_args({})
    assert float(args[args.index("--min-amt") + 1]) == v7.MIN_AMT
    assert args[args.index("--rank") + 1] == v7.RANK


def test_failed_screen_cannot_return_previous_daily_plan(tmp_path, monkeypatch):
    reports = tmp_path / "reports"
    reports.mkdir()
    plan = reports / "pick_v7.json"
    plan.write_text('{"candidates":[{"code":"archived"}]}', encoding="utf-8")
    before = plan.read_bytes()
    source, output = tmp_path / "input.json", tmp_path / "output.json"
    source.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(screen_v7, "ROOT", tmp_path)
    monkeypatch.setattr(sys, "argv", ["screen", "--input", str(source), "--output", str(output)])

    def fail(cmd, **kwargs):
        assert Path(cmd[cmd.index("--out") + 1]) != plan
        assert kwargs["check"]
        raise subprocess.CalledProcessError(4, cmd, stderr="样本不足")

    monkeypatch.setattr(subprocess, "run", fail)
    assert screen_v7.main() == 2
    assert json.loads(output.read_text(encoding="utf-8")) == {"ok": False, "error": "样本不足"}
    assert plan.read_bytes() == before


def test_tail_cache_preserves_other_updates(tmp_path):
    cache = tmp_path / "tail.pkl"
    update_cache(cache, {"a": 1, "b": 2})
    assert update_cache(cache, {"b": 3, "c": 4}) == 3
    assert pickle.loads(cache.read_bytes()) == {"a": 1, "b": 3, "c": 4}
