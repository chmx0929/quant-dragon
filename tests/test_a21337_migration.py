"""限价版切换、日期与只读 CLI 验收。book 只用于回归历史日结。正式运行只使用临时目录与模拟输入。"""

from datetime import datetime
from types import SimpleNamespace
import json
import math
from pathlib import Path
import subprocess
import sys

import pytest

from config import a21337 as cfg
from online.a21337 import archive, cli, provider, service
from research.a21337.tuned2026 import book

ROOT = Path(__file__).resolve().parents[1]


def last(side=1277, pos=None):
    return dict(
        date="20261216",
        next_day="20261217",
        side=side,
        code="000001.SZ" if not pos else "",
        name="样例",
        has_buy=not pos,
        position=pos,
        has_sell=bool(pos and pos["exit_reason"]),
    )


def row(**opts):
    return SimpleNamespace(
        **dict(
            dict(
                open=9.9,
                pre_close=10,
                up_limit=11,
                down_limit=9,
                close=10,
                adj_factor=1,
                halted=False,
                st=False,
            ),
            **opts,
        )
    )


def test_profile_workbook_and_cli_are_isolated(tmp_path):
    assert cfg.RULE_PROFILE == "a21337_limit_v3" and cfg.STATUS == "active"
    assert cfg.CONCEPTS == 323 and cfg.SINGLE_POSITION
    assert cfg.BUDGET_BP == 5000 and cfg.MORNING_STOP == "092300"
    assert [(x.buy, x.market, x.cap, x.sell) for x in cfg.BRANCHES.values()] == [
        (2903, 33, 0, 136),
        (1277, 11, 0, 226),
    ]
    projects = json.loads((ROOT / "config/feishu_projects.json").read_bytes())
    assert projects["a21337"]["spreadsheet_token"] == "EnCLsqYW9hzwGjtXLzAc2Hfjn5e"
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


@pytest.mark.parametrize(
    "opts",
    [
        {"open": 10},
        {"open": 10.01},
        {"open": 11},
        {"halted": True},
        {"st": True},
        {"pre_close": math.nan},
        {"open": 8.99},
        {"up_limit": math.nan},
        {"open": math.nan, "close": math.nan, "halted": True},
    ],
)
def test_invalid_open_or_no_discount_cancels(opts):
    pos, event = book.settle("20261217", last(), book.quote(row(**opts)), True)
    assert pos is None and event["kind"] == "取消"


def test_no_morning_cancels_and_single_day_drawdown_never_sells_intraday():
    tick = book.quote(row(close=9.50))
    assert book.settle("20261217", last(), tick, False)[0] is None
    pos, event = book.settle("20261217", last(), tick, True)
    assert (
        event["kind"] == "模型买入"
        and pos["days"] == 1
        and pos["exit_reason"] == "收盘回撤"
    )
    with pytest.raises(provider.InputError):
        book.settle("20261217", dict(last(pos=pos), date="20261217"), tick, True)
    plan = dict(last(pos=pos), date="20261217", next_day="20261218")
    pos, event = book.settle("20261218", plan, book.quote(row(open=9)), False)
    assert event["kind"] == "延卖" and pos["trigger"] == "20261217"
    plan = dict(last(pos=pos), date="20261218", next_day="20261221")
    pos, event = book.settle(
        "20261221", plan, book.quote(row(open=10.1, st=True)), False
    )
    assert (
        pos is None
        and event["kind"] == "模型卖出"
        and event["gain"] == pytest.approx(10.1 / 9.9 - 1)
    )


@pytest.mark.parametrize("side,hold", [(2903, 6), (1277, 4)])
def test_holding_days_include_entry_and_original_exit_survives_switch(side, hold):
    days = [
        "20261216",
        "20261217",
        "20261218",
        "20261221",
        "20261222",
        "20261223",
        "20261224",
    ]
    pos = None
    for t in range(1, hold + 1):
        plan = dict(
            last(side if t == 1 else 418, pos), date=days[t - 1], next_day=days[t]
        )
        pos, event = book.settle(days[t], plan, book.quote(row()), True)
        assert pos["days"] == t and pos["side"] == side
        assert bool(pos["exit_reason"]) == (t == hold)
    assert pos["exit_reason"] == "持有到期"


def test_suspended_mark_and_adjusted_split_do_not_fake_an_exit():
    pos, _ = book.settle("20261217", last(), book.quote(row()), True)
    prior = dict(last(pos=pos), date="20261217", next_day="20261218")
    tick = book.quote(
        row(open=5, close=5, pre_close=5, up_limit=5.5, down_limit=4.5, adj_factor=2)
    )
    pos, _ = book.settle("20261218", prior, tick, True)
    assert pos["peak"] == 10 and not pos["exit_reason"]
    prior = dict(last(pos=pos), date="20261218", next_day="20261221")
    tick = book.quote(row(halted=True, open=math.nan, close=math.nan))
    pos, _ = book.settle("20261221", prior, tick, False)
    assert pos["stale"] and pos["mark"] == 10 and pos["days"] == 3


def test_handoff_rejects_any_other_plan_and_detects_modification(tmp_path, monkeypatch):
    p = tmp_path / "plan_20261216.json"
    raw = dict(
        date=cfg.PREVIOUS_DAY,
        signal_day=cfg.PREVIOUS_DAY,
        rule="a21337_v1",
        algo=cfg.ALGO,
        has_buy=False,
        code="",
    )
    provider.store(p, raw)
    monkeypatch.setattr(cfg, "HANDOFF_SHA", provider.digest(p))
    cal = dict(day=cfg.EFFECTIVE, previous=cfg.PREVIOUS_DAY)
    assert archive.previous(tmp_path, cal)["next_day"] == cfg.EFFECTIVE
    provider.store(p, dict(raw, has_buy=True))
    with pytest.raises(provider.InputError, match="校验"):
        archive.previous(tmp_path, cal)
    with pytest.raises(provider.InputError, match="缺少"):
        archive.previous(tmp_path, dict(day="20261218", previous="20261217"))


def test_morning_idempotent_retry_and_archive_tampering(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    live = tmp_path / "live"
    day = cfg.EFFECTIVE
    raw = dict(
        date=cfg.PREVIOUS_DAY,
        signal_day=cfg.PREVIOUS_DAY,
        rule="a21337_v1",
        algo=cfg.ALGO,
        has_buy=False,
        code="",
    )
    p = live / "plan_20261216.json"
    provider.store(p, raw)
    monkeypatch.setattr(cfg, "HANDOFF_SHA", provider.digest(p))
    monkeypatch.setattr(
        provider, "calendar", lambda pro, d: dict(day=d, previous=cfg.PREVIOUS_DAY)
    )
    args = dict(
        pro=object(),
        now=lambda: datetime(2026, 12, 17, 9, tzinfo=provider.SH),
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
    assert archive.inspect_chain(live)["verified_mornings"] == 1
    provider.store(path, dict(restored, approved=True))
    with pytest.raises(provider.InputError, match="校验失败"):
        service.execute("morning", day, **args, publish=calls.append)
    assert len(calls) == 1


def test_freshness_and_no_publisher_on_replay(monkeypatch):
    day = "20261217"
    for mode, h, m in (
        ("morning", 8, 59),
        ("morning", 9, 25),
        ("morning", 9, 30),
        ("plan", 19, 59),
    ):
        with pytest.raises(provider.InputError):
            service.window(mode, day, datetime(2026, 12, 17, h, m, tzinfo=provider.SH))
    with pytest.raises(provider.InputError, match="上海时区"):
        service.window("morning", day, datetime(2026, 12, 17, 9, 5))
    monkeypatch.setattr(
        service, "execute", lambda *a, **kw: pytest.fail("回放触发生产流程")
    )
    monkeypatch.setattr(service, "replay", lambda d: dict(date=d, mode="replay"))
    assert cli.main(["run", "--replay", "--date", "20261216", "--json"]) == 0
    with pytest.raises(SystemExit):
        cli.main(["run", "--from-artifacts"])
