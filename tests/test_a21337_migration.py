"""限价版切换、日期与只读 CLI 验收。模拟运行只使用临时目录与离线输入。"""

from datetime import datetime
import json
from pathlib import Path
import subprocess
import sys

import pytest

from config import a21337 as cfg
from online.a21337 import archive, cli, provider, service
from shutil import copytree

ROOT = Path(__file__).resolve().parents[1]


def test_profile_workbook_and_cli_are_isolated(tmp_path):
    assert cfg.RULE_PROFILE == "a21337_limit_v4" and cfg.STATUS == "active"
    assert cfg.CONCEPTS == 323 and cfg.SINGLE_POSITION
    assert cfg.BUDGET_BP == 5000 and cfg.MORNING_STOP == "092300"
    assert [(x.buy, x.market, x.cap, x.sell) for x in cfg.BRANCHES.values()] == [
        (2903, 33, -50, 136),
        (1277, 11, 0, 226),
    ]
    projects = json.loads((ROOT / "config/feishu_projects.json").read_bytes())
    assert projects["a21337"]["spreadsheet_token"] == "KSo6s49NphYpxAtNn1ScT0whncc"
    for action in ("push", "run"):
        p = subprocess.run(
            [
                sys.executable,
                str(ROOT / "scripts/a21337.py"),
                action,
                "--date",
                "20261216",
                "--no-feishu",
            ],
            cwd=tmp_path,
            capture_output=True,
            encoding="utf8",
        )
        assert p.returncode == 1 and "上海当日" in p.stderr
    assert not list(tmp_path.iterdir())


def test_handoff_rejects_any_other_plan_and_detects_modification(tmp_path, monkeypatch):
    p = tmp_path / "plan_20261216.json"
    raw = dict(
        date=cfg.ORIGIN,
        signal_day=cfg.ORIGIN,
        rule="a21337_v1",
        algo=cfg.ALGO,
        has_buy=False,
        code="",
    )
    provider.store(p, raw)
    monkeypatch.setattr(cfg, "ORIGIN_SHA", provider.digest(p))
    cal = dict(day=cfg.PREVIOUS_DAY, previous=cfg.ORIGIN)
    assert archive.previous(tmp_path, cal)["next_day"] == cfg.PREVIOUS_DAY
    provider.store(p, dict(raw, has_buy=True))
    with pytest.raises(provider.InputError, match="校验"):
        archive.previous(tmp_path, cal)
    with pytest.raises(provider.InputError, match="缺少"):
        archive.previous(tmp_path, dict(day="20261218", previous="20261217"))


def test_morning_idempotent_retry_and_archive_tampering(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    live = tmp_path / "live"
    day = cfg.EFFECTIVE
    copytree(ROOT / "tests/fixtures/bridge", live)
    monkeypatch.setattr(
        provider, "calendar", lambda pro, d: dict(day=d, previous=cfg.PREVIOUS_DAY)
    )
    args = dict(
        pro=object(),
        now=lambda: datetime(2026, 12, 18, 9, tzinfo=provider.SH),
        cache=cache,
        live=live,
    )
    path = archive.address(live, "morning", day)
    calls = []
    data = service.execute("morning", day, **args, preview=True, publish=calls.append)
    assert data["mode"] == "preview" and not path.exists() and not calls

    def fail(value):
        assert path.exists()
        raise RuntimeError("模拟中断")

    with pytest.raises(RuntimeError):
        service.execute("morning", day, **args, publish=fail)
    monkeypatch.setattr(
        provider, "calendar", lambda *a: pytest.fail("重试不应取新行情")
    )
    restored = service.execute("morning", day, **args, publish=calls.append)
    assert (
        not restored["approved"]
        and calls == [restored]
        and "空仓" in restored["decision"]
    )
    assert archive.inspect_chain(live)["verified_mornings"] == 2
    provider.store(path, dict(restored, approved=True))
    with pytest.raises(provider.InputError, match="校验失败"):
        service.execute("morning", day, **args, publish=calls.append)
    assert len(calls) == 1


def test_freshness_and_no_publisher_on_replay(monkeypatch):
    day = cfg.EFFECTIVE
    for mode, h, m in (
        ("morning", 8, 59),
        ("morning", 9, 25),
        ("morning", 9, 30),
        ("plan", 19, 59),
    ):
        with pytest.raises(provider.InputError):
            service.window(mode, day, datetime(2026, 12, 18, h, m, tzinfo=provider.SH))
    with pytest.raises(provider.InputError, match="上海时区"):
        service.window("morning", day, datetime(2026, 12, 18, 9, 5))
    monkeypatch.setattr(
        service, "execute", lambda *a, **kw: pytest.fail("回放触发生产流程")
    )
    from online.a21337.gh45 import service as active
    monkeypatch.setattr(active, "execute", lambda *a, **kw: pytest.fail("回放触发 GH45 正式流程"))
    monkeypatch.setattr(service, "replay", lambda d, live, cache: dict(date=d, mode="replay"))
    assert cli.main(["run", "--replay", "--date", "20261216", "--json"]) == 0
    with pytest.raises(SystemExit):
        cli.main(["run", "--from-artifacts"])
