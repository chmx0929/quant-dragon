"""P01 角色单仓的真实入口与日期边界。所有归档、账户、投递均隔离。"""

import json
from datetime import datetime
from types import SimpleNamespace as Obj

import numpy as np
import pandas as pd
import pytest

from config import roles_online as rules, v7
from engine.v7_peer import Book, Wave, stats
from engine.v7_execution import high_open_cutoff
from online.p01 import (
    roles_account as account,
    roles_archive as arch,
    roles_data as data,
)
from online.p01 import roles_run as live, roles_refresh as ref, roles_sheet as sheet
from online.p01 import roles_pick as pick, roles_exit as risk, quant_v7 as q
from online.p01.exit_v7 import carry_pending_exits
from scripts import auction_check

DAY, PREV, NEXT = "20261214", "20261211", "20261215"
A, B, C, D, E = ("600001.SH", "600002.SH", "600003.SH", "600004.SH", "600005.SH")


def test_role_auction_uses_reference_and_clears_previous_buy(tmp_path, monkeypatch):
    class Time:
        @staticmethod
        def now(tz=None):
            assert str(tz) == "Asia/Shanghai"
            return datetime(2026, 12, 15, 9, 26, tzinfo=tz)

    quote = dict(ts_code=A, trade_date=NEXT, open=10.2, close=10.29)
    band = dict(ts_code=A, trade_date=NEXT, pre_close=10, up_limit=11, down_limit=9)
    pro = Obj(
        trade_cal=lambda **kw: pd.DataFrame(
            [dict(cal_date=NEXT, is_open=1, pretrade_date=DAY)]
        ),
        stk_auction_o=lambda **kw: pd.DataFrame([quote]),
        stk_limit=lambda **kw: pd.DataFrame([band]),
    )
    monkeypatch.setattr("scripts.backtest_ab_tx._pro", lambda: pro)
    monkeypatch.setattr(auction_check, "datetime", Time)
    monkeypatch.setattr(auction_check, "OUT", tmp_path / "auction.json")
    monkeypatch.setattr(auction_check, "archived_candidate", lambda *_: (A, "buy", []))
    monkeypatch.setattr(auction_check, "opening_checks", lambda *_: ("", ""))
    monkeypatch.setattr("sys.argv", ["auction_check"])

    def check(expected):
        assert auction_check.main() == (2 if expected == "pending" else 0)
        doc = json.loads(auction_check.OUT.read_text(encoding="utf8"))
        assert doc["date"] == NEXT and doc["verdict"] == expected
        return doc

    assert check("buy")["abort_open_above"] == 10.3
    quote["close"] = 10.30
    assert check("skip")["high_open"]
    quote["close"] = 10.29
    for key, bad in (
        ("ts_code", B),
        ("trade_date", DAY),
        ("pre_close", None),
        ("up_limit", float("nan")),
        ("down_limit", 10.4),
        ("down_limit", None),
    ):
        check("buy")
        old = band[key]
        band[key] = bad
        assert "abort_open_above" not in check("pending")
        band[key] = old
    quote["close"] = 11.01
    check("pending")
    quote["close"] = 10.29
    monkeypatch.setattr("sys.argv", ["auction_check", "--code", A])
    check("quote_only")


def test_config_dates_are_signal_dates():
    assert v7.online_snapshot(PREV)["profile"] == "p01_net"
    assert v7.online_snapshot(DAY) == rules.params_snapshot()
    assert v7.online_snapshot()["sha256"] == "5fd30d26240fba23"
    assert rules.REFERENCE == "cond-peer-12-4-19-1"
    assert [r["cmd"] for r in v7.SCHEDULE] == [
        "scripts/quant_v7.py push --harness",
        "scripts/quant_v7.py run --harness",
    ]


def test_explicit_legacy_ambiguity_is_blocked(monkeypatch):
    monkeypatch.setattr(v7, "ABORT_OPEN_GAP_PCT", 3.0)
    with pytest.raises(RuntimeError, match="基础参数"):
        rules.params_snapshot()


def test_prices_and_order():
    assert not pick.rise_pass(5.5)
    assert pick.rise_pass(5.5001) and pick.rise_pass(9.5)
    assert not pick.rise_pass(9.5001)
    assert not pick.above(3.91 + 4.44e-16, 3.91)
    assert pick.above(3.92, 3.91)

    def c(code, strong, weak, rank):
        return dict(code=code, peer=dict(weak=weak, strong=strong), insec=rank)

    universe = [
        c(A, False, False, (5, -6, 2)),
        c(B, True, True, (8, -6, 1)),
        c(C, True, False, (1, -8, 1)),
        c(D, True, False, (1, -7, 1)),
        c(E, True, False, (1, -7, 2)),
    ]
    assert [r["code"] for r in pick.order(universe)] == [E, D, C, A]


def test_ex_rights_and_missing_quotes_do_not_create_returns():
    p = Obj(
        close=np.array([[10.0], [5.0], [np.nan], [5.1]]),
        factor=np.array([[1.0], [2.0], [2.0], [2.0]]),
        valid=np.ones((4, 1), bool),
        seasoned=np.ones((4, 1), bool),
        delisted=np.zeros((4, 1), bool),
    )
    p.open = p.close.copy()
    p.pre_close = p.close.copy()
    p.amount = p.close.copy()
    p.pct = np.array([[0.0], [0.0], [np.nan], [2.0]])
    data.reprice(p)
    assert p.ret[1, 0] == 0 and p.mark[2, 0] == 10 and not p.available[2, 0]
    assert p.ret[3, 0] == pytest.approx(0.02)
    p.factor[0, 0] = 0
    with pytest.raises(ValueError, match="因子"):
        data.reprice(p)


@pytest.mark.parametrize(
    "price,reference,upper,lower,valid,halted,ok",
    [
        (10.29, 10.0, 11.0, 9.0, True, False, True),
        (10.30, 10.0, 11.0, 9.0, True, False, False),
        (10.31, 10.01, 11.0, 9.0, True, False, True),
        (10.32, 10.01, 11.0, 9.0, True, False, False),
        (10.0, 10.0, 11.0, 9.0, False, False, False),
        (10.0, 10.0, 11.0, 9.0, True, True, False),
        (10.0, 10.0, 10.0, 9.0, True, False, False),
        (10.0, 10.0, 99999.999, 0.01, True, False, False),
        (8.0, 10.0, 11.0, 9.0, True, False, False),
        (10.0, None, 11.0, 9.0, True, False, False),
        (np.nan, 10.0, 11.0, 9.0, True, False, False),
    ],
)
def test_buy_open(price, reference, upper, lower, valid, halted, ok):
    assert (
        bool(
            risk.opening_allowed(
                "buy", price, reference, upper, lower, eligible=valid, halted=halted
            )
        )
        is ok
    )


def test_sell_open_accepts_st_exit_only_if_tradable():
    assert risk.opening_allowed("sell", 9.01, None, 11, 9, eligible=False, halted=False)
    assert not risk.opening_allowed("sell", 9, None, 11, 9, eligible=True, halted=False)
    assert not risk.opening_allowed("sell", 10, None, 11, 9, eligible=True, halted=True)
    assert float(high_open_cutoff(10.01, 3.0)) == 10.32


def sample():
    days = ["20261208", "20261209", "20261210", PREV, DAY, NEXT]
    codes = [A, B, C, D, E]
    x = np.ones((len(days), len(codes)), dtype=bool)
    p = Obj(
        days=days,
        pos={d: i for i, d in enumerate(days)},
        codes=codes,
        col={c: i for i, c in enumerate(codes)},
        suitable=x.copy(),
        available=x.copy(),
        bounded=x.copy(),
        ret=np.zeros_like(x, float),
    )
    p.ret[4] = [-0.10, 0.04, 0.04, 0.04, 0.04]
    p.ret[5] = [0.10, -0.02, -0.02, 0.06, 0.05]
    waves = [
        Wave(0, 0, 2, (0, 1, 2, 3, 4), (3, 12, 12, 2, 0), 0.15, 0.6),
        Wave(1, 0, 3, (0, 2, 3, 4), (0, 0, 0, 0), 0.14, 0.7),
        Wave(2, 1, 4, (0, 1, 2, 3, 4), (15, 0, 0, 0, 0), 0.13, 0.8),
    ]
    return Book(p, waves)


def test_date_locked_multirole_and_excluding_self():
    b = sample()
    lk = b.link(DAY, A)
    assert lk["wave"] == 0 and lk["confirmed"] == "20261210"
    entry = b.measure(DAY, A, lk)
    assert entry["roles"] == ["龙头", "中军"] and entry["strong"]
    assert entry["group"]["mean"] == pytest.approx(0.04)
    assert b.link(NEXT, A)["wave"] == 2
    row = b.measure(NEXT, A, lk)
    assert row["weak"] and row["strong"] is False
    assert row["flex"]["weak"] and row["followers"]["weak"]
    assert not b.measure(NEXT, A, None)["weak"]
    with pytest.raises(ValueError, match="当日"):
        b.measure(DAY, A, b.freeze(b.waves[-1]))
    b.p.bounded[-1, 1] = False
    assert not b.measure(NEXT, A, lk)["weak"]
    b.p.suitable[3, 0] = False
    assert b.link(DAY, A) is None


def test_lock_has_finite_age():
    b = sample()
    p = b.p
    p.days = [f"d{i:03d}" for i in range(124)]
    p.pos = {d: i for i, d in enumerate(p.days)}
    p.suitable = np.ones((124, 5), bool)
    frozen = Book(p, [b.waves[0]])
    assert frozen.link("d122", A)["wave"] == 0
    assert frozen.link("d123", A) is None


def test_peer_edges_and_exit_protection():
    assert stats([0.02, 0.01, 0.02, 0, 0])["strong"]
    assert not stats([0.02, 0.01, 0.02])["strong"]
    assert stats([-0.01, -0.01])["weak"]
    assert not stats([-0.04, 0])["weak"]
    assert not stats([])["weak"]
    assert risk.triggers([20], False, {"weak": True})[0] == ["follow"]
    assert risk.triggers([20, 20, 20], False, {"weak": False})[0] == []
    assert risk.triggers([20, 20, 20, 19], False, {"weak": False})[0] == [
        "trail_give",
        "max_hold",
    ]
    assert risk.triggers([20, 20, 20, 19], True, {"weak": True})[0] == ["follow"]
    assert risk.triggers([20, 20, 20, 19], True, {"weak": False})[0] == []


def proposal():
    return dict(
        rule_profile=rules.RULE_PROFILE,
        market_pass=True,
        tail30_missing=[],
        candidates=[
            dict(code=A, peer_lock=None, peer={"weak": False, "strong": False})
        ],
    )


def test_carry_partial_sell_no_double_open():
    prev = dict(
        date=DAY,
        positions=[
            dict(
                action="sell",
                code=B,
                entry_date=PREV,
                rule="follow",
                reasons=["群弱"],
                exit_signal_date=DAY,
            )
        ],
    )
    row = dict(code=B, entry_date=PREV, shares=50, action="hold", protected=True)
    carry_pending_exits([row], prev, NEXT)
    assert row["exit_signal_date"] == DAY and row["rule"] == "follow"
    recon = dict(status="consistent", derived=[row])
    result = q.entry_plan(
        proposal(),
        dict(status="ok", positions=[row]),
        recon,
        dict(level="ok", block_new=False),
    )
    assert (
        result["sell_codes"] == [B]
        and result["mode"] == "full"
        and result["no_rotation"]
        and not result["buy_code"]
    )


def test_no_second_rank_after_account_or_data_block():
    rec = proposal()
    rec["candidates"].append(dict(code=B))
    exits = dict(status="empty", positions=[])
    recon = dict(status="consistent", derived=[])
    good = dict(level="ok", block_new=False)
    assert risk.plan(rec, exits, recon, good)["buy_code"] == A
    assert risk.plan(dict(rec, candidates=[]), exits, recon, good)["mode"] == "flat"
    for x in (dict(level="L1", block_new=True), None, dict(level="unknown")):
        assert risk.plan(rec, exits, recon, x)["buy_code"] is None
    for x in (
        None,
        dict(status="mismatch"),
        dict(status="consistent", derived=[dict(code=A)]),
    ):
        assert risk.plan(rec, exits, x, good)["buy_code"] is None
    rec["tail30_missing"] = [B]
    assert risk.plan(rec, exits, recon, good)["mode"] == "unverified"
    rec["tail30_missing"] = []
    rec["candidates"][0]["peer"]["weak"] = True
    assert risk.plan(rec, exits, recon, good)["buy_code"] is None


def test_transition_skips_old_snapshot_and_auction(monkeypatch, tmp_path):
    def forbidden(*a, **kw):
        pytest.fail("首晨禁止访问原计划、旧买单及账户")

    monkeypatch.setattr(live, "snapshot", forbidden)
    monkeypatch.setattr(live, "fingerprint", forbidden)
    rec, message = live.morning(dict(day=DAY, previous=PREV), tmp_path)
    assert (
        rec is None
        and message == live.TRANSITION + live.RISK
        and "600467" not in message
    )
    assert (
        auction_check.archived_candidate(PREV, datetime(2026, 12, 14, 9, 26))[0] == ""
    )


def fake_payload(root):
    book = sample()
    book.p.days = book.p.days[:-1]
    rec = proposal()
    rec["candidates"][0].update(name="样例", type="B", abort_open_above=10.3)
    rec.update(
        date=DAY,
        rule_effective_date=DAY,
        reference=rules.REFERENCE,
        market="非多头",
        sent_score=61,
        limit_up_count=55,
        before_peer=1,
        n_candidates=1,
        all_candidates=rec["candidates"],
    )
    exits = dict(status="empty", date=DAY, positions=[])
    kill = dict(level="ok", block_new=False)
    plan = risk.plan(rec, exits, dict(status="consistent", derived=[]), kill)
    ctx = dict(
        previous=PREV,
        next_day=NEXT,
        entry_plan=plan,
        account_sha256="acct",
        kill_switch=kill,
        cutoff=rules.CUTOFF,
        historical_replay=False,
        exit_decision=exits,
        reconcile_status="consistent",
        data_dates=dict(
            aligned=True,
            **dict.fromkeys(("target", "daily", "concept", "etf", "index"), DAY),
        ),
    )
    funnel = dict(
        date=DAY,
        mode="full",
        universe=1,
        stages=[],
        survivors=[A],
        check=dict(ok=True),
        gates=[],
    )
    stamp = datetime(2026, 12, 14, 20, 15, tzinfo=ref.SH)
    return arch.commit(root, rec, funnel, ctx, book, stamp), funnel


def test_morning_requires_exact_day_and_account(tmp_path, monkeypatch):
    rec, _ = fake_payload(tmp_path)
    monkeypatch.setattr(live, "fingerprint", lambda *a: "acct")
    cal = dict(day=NEXT, previous=DAY)
    assert A in live.morning(cal, tmp_path)[1]
    assert arch.lock_for(DAY, A, tmp_path) is None
    with pytest.raises(ValueError):
        arch.lock_for(DAY, B, tmp_path)
    with pytest.raises(ValueError):
        live.morning(dict(day="20261216", previous=DAY), tmp_path)
    monkeypatch.setattr(live, "fingerprint", lambda *a: "changed")
    with pytest.raises(ValueError, match="账户"):
        live.morning(cal, tmp_path)
    with pytest.raises(ValueError, match="已归档"):
        fake_payload(tmp_path)
    rec["generated_at"] = "2026-12-14T19:59:00+08:00"
    with pytest.raises(ValueError):
        arch.verify(rec, DAY)


@pytest.mark.parametrize("broken", ["pick", "daily", "book"])
def test_tamper_evidence(tmp_path, broken):
    rec, _ = fake_payload(tmp_path)
    daily = tmp_path / "data/live/daily_20261214.json"
    meta = arch.read_json(daily)
    if broken == "pick":
        rec["context"]["entry_plan"]["buy_code"] = B
        (tmp_path / meta["pick_file"]).write_text(json.dumps(rec), encoding="utf8")
    elif broken == "daily":
        meta["run_date"] = NEXT
        daily.write_text(json.dumps(meta), encoding="utf8")
    else:
        (tmp_path / rec["context"]["role_book"]["file"]).write_bytes(b"changed")
    with pytest.raises(ValueError):
        arch.snapshot(DAY, tmp_path)


def test_session_and_delayed_provider(monkeypatch):
    frame = pd.DataFrame(
        [
            dict(cal_date=DAY, is_open=1, pretrade_date=PREV),
            dict(cal_date=NEXT, is_open=1, pretrade_date=DAY),
        ]
    )
    pro = Obj(trade_cal=lambda **kwargs: frame)
    assert ref.session(pro, DAY) == dict(day=DAY, previous=PREV, upcoming=[NEXT])
    frame.loc[1, "pretrade_date"] = PREV
    with pytest.raises(ValueError, match="不连续"):
        ref.session(pro, DAY)
    frame.loc[1, "pretrade_date"] = DAY
    frame.loc[0, "is_open"] = 0
    assert ref.session(pro, DAY) is None
    with pytest.raises(ValueError):
        ref.session(pro, "20261213")
    attempts = iter([0, 1])

    def loading():
        if not next(attempts):
            raise ValueError("延迟")
        return 42

    monkeypatch.setattr(ref.time, "sleep", lambda seconds: None)
    assert ref.ready(loading, "行情", lambda m: None, delays=[1]) == 42


def test_sheet_writes_are_idempotent_and_scoped(tmp_path, monkeypatch):
    rec, funnel = fake_payload(tmp_path)
    current = {
        sheet.SIGNALS: [sheet.SIGNAL_COLUMNS, [PREV, "旧计划"]],
        sheet.FUNNEL: [sheet.FUNNEL_COLUMNS, ["原数据"], [sheet.HISTORY], ["留存"]],
        sheet.POSITIONS: [
            sheet.POSITION_COLUMNS,
            ["旧持仓区"],
            [sheet.HISTORY],
            ["留存"],
        ],
        sheet.TRADES: [sheet.TRADE_COLUMNS, ["角色回放"], ["回测"]],
        sheet.LOG: [["时间", "任务", "结果", "备注"]],
    }
    calls = []

    class WB:
        def installed(self):
            assert current[sheet.SIGNALS][0] == sheet.SIGNAL_COLUMNS

        def get(self, n):
            return current[n]

        def put(self, n, before, after):
            assert sheet.equal(current[n], before)
            calls.append(n)
            current[n] = sheet.compact(after)

    monkeypatch.setattr(sheet, "ROOT", tmp_path)
    monkeypatch.setattr(sheet, "LOCK", tmp_path / "guard.lock")
    monkeypatch.setattr(sheet, "Workbook", WB)
    monkeypatch.setattr(sheet, "snapshot", lambda d: rec)
    monkeypatch.setattr(sheet, "fingerprint", lambda *a: "acct")
    monkeypatch.setattr(sheet, "actual_rows", lambda *a: [])
    sheet.sync(None, label="09:00 晨间提醒", status="ok")
    assert calls == [sheet.LOG]
    sheet.sync(rec, label="20:00 主选股", status="ok")
    sheet.sync(rec, label="20:00 主选股", status="ok")
    calls.clear()
    sheet.sync(rec, label="09:00 晨间提醒", status="ok")
    assert calls == [sheet.LOG]
    assert len(current[sheet.SIGNALS]) == 3 and current[sheet.SIGNALS][2][0] == PREV
    assert current[sheet.FUNNEL][-1][1] == "个股层"
    assert ["留存"] not in current[sheet.FUNNEL]
    assert current[sheet.POSITIONS][-1] == ["留存"]
    assert len(current[sheet.TRADES]) == 3
    with pytest.raises(ValueError):
        sheet.funnel_rows(rec, dict(funnel, universe=2))


def test_bad_account_is_never_flat(tmp_path):
    root = tmp_path / "data/live"
    root.mkdir(parents=True)
    (root / "v7_positions.json").write_text('{"positions":[]}', encoding="utf8")
    (root / "v7_fills.jsonl").write_text("", encoding="utf8")
    with pytest.raises(ValueError, match="台账"):
        account.account(tmp_path, DAY)
    (root / "v7_fills.jsonl").write_text(
        json.dumps(dict(date=NEXT, code=A, side="buy", shares=100, price=10)),
        encoding="utf8",
    )
    with pytest.raises(ValueError, match="未来"):
        account.account(tmp_path, DAY)


@pytest.mark.parametrize(
    "hour,minute,mode,expected",
    [(9, 0, "push", 0), (20, 0, "run", 0), (19, 59, "run", 3), (9, 25, "push", 3)],
)
def test_archived_executor_on_switch_day(hour, minute, mode, expected, monkeypatch, tmp_path, capsys):
    from online.p01 import roles_maintenance as maintenance

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 14, hour, minute, tzinfo=tz)

    monkeypatch.setattr(live, "datetime", Clock)
    monkeypatch.setattr(q, "LOCK", tmp_path / "lock")
    monkeypatch.setattr(q, "log_event", lambda *a: None)
    monkeypatch.setattr(live, "get_pro", lambda: object())
    monkeypatch.setattr(
        ref, "session", lambda pro, d: dict(day=DAY, previous=PREV, upcoming=[NEXT])
    )

    def forbidden(*a, **kw):
        pytest.fail("不可调用旧版执行或重复通知")

    monkeypatch.setattr(q, "cmd_run", forbidden)
    monkeypatch.setattr(q, "cmd_push", forbidden)
    monkeypatch.setattr(live, "snapshot", forbidden)
    monkeypatch.setattr(live, "fingerprint", forbidden)
    import quant.notify as notify

    monkeypatch.setattr(notify, "send_report", forbidden)
    synced = []
    started = []

    def write_table(payload, **kw):
        print("内部写表进度")
        synced.append(payload)

    monkeypatch.setattr(sheet, "sync", write_table)
    monkeypatch.setattr(maintenance, "start", started.append)
    monkeypatch.setattr(
        live, "evening", lambda *a: (fake_payload(tmp_path)[0], "正式收盘测试")
    )
    # 保留归档执行器的隔离回归，正式 CLI 已禁止触发旧角色。
    assert live.run(Obj(cmd=mode, harness=True, date=None)) == expected
    captured = capsys.readouterr()
    output = captured.out.strip()
    assert "内部写表进度" not in output
    if not expected:
        assert "内部写表进度" in captured.err
    if expected:
        assert not synced and not started
    elif mode == "push":
        assert synced == [None] and not started
        assert output == live.TRANSITION + live.RISK
    else:
        assert synced[0]["rule_profile"] == rules.RULE_PROFILE
        assert started == [DAY] and output == "正式收盘测试"


def test_cli_sheet_failure_preserves_transition_only(monkeypatch, tmp_path, capsys):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 14, 9, tzinfo=tz)

    def fail_sync(payload, **kwargs):
        assert payload is None
        raise ValueError("不应转发接口明细或令牌")

    events, alerts = [], []
    monkeypatch.setattr(live, "datetime", Clock)
    monkeypatch.setattr(q, "LOCK", tmp_path / "lock")
    monkeypatch.setattr(q, "log_event", lambda label, event: events.append(event))
    monkeypatch.setattr(live, "get_pro", lambda: object())
    monkeypatch.setattr(ref, "session", lambda pro, d: dict(day=DAY, previous=PREV))
    monkeypatch.setattr(sheet, "sync", fail_sync)
    monkeypatch.setattr(sheet, "log_result", lambda *a: alerts.append(a))
    assert live.run(Obj(cmd="push", date=None, harness=True)) == 5
    body = capsys.readouterr().out
    assert body.startswith(live.TRANSITION) and "飞书表更新未完成" in body
    assert "600467" not in body and "令牌" not in body
    assert events[0]["exit_code"] == 5 and events[0]["n_recommend"] == 0
    assert len(alerts) == 1 and alerts[0][1] == "FAIL"


def test_cli_stale_morning_fails_closed(monkeypatch, tmp_path, capsys):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 15, 9, tzinfo=tz)

    monkeypatch.setattr(live, "datetime", Clock)
    monkeypatch.setattr(q, "LOCK", tmp_path / "lock")
    monkeypatch.setattr(q, "log_event", lambda *a: None)
    monkeypatch.setattr(live, "get_pro", lambda: object())
    monkeypatch.setattr(ref, "session", lambda pro, d: dict(day=NEXT, previous=DAY))
    monkeypatch.setattr(live, "snapshot", lambda d: arch.snapshot(d, tmp_path))
    monkeypatch.setattr(sheet, "log_result", lambda *args: None)
    monkeypatch.setattr(live, "evening", lambda *a: pytest.fail("禁止晨间补跑收盘"))
    assert live.run(Obj(cmd="push", date=None, harness=True)) == 6
    report = capsys.readouterr().out
    assert "不使用旧计划" in report and "600467" not in report


def test_live_maintenance_has_no_other_signal_writers():
    from online.p01.roles_maintenance import jobs

    names = {cmd[0] for cmd in jobs(DAY)}
    assert names == {
        "check_pit_archive.py",
        "refresh_minutes_daily.py",
        "refresh_aux_daily.py",
        "export_panel_v7.py",
        "export_quantbox_rank.py",
    }


def test_official_limit_pagination_and_duplicates():
    def limits(offset, **kwargs):
        return pd.DataFrame(
            [
                dict(trade_date=DAY, ts_code=str(n), up_limit=10, down_limit=8)
                for n in range(offset, min(offset + 5000, 5660))
            ]
        )

    assert len(ref.fetch_limits(Obj(stk_limit=limits), DAY)) == 5660
    with pytest.raises(ValueError, match="重复"):
        ref.fetch_limits(Obj(stk_limit=lambda **kw: limits(0)), DAY)


def test_handoff_tasks_are_the_validated_commands():
    from online.p01.roles_preflight import validate_schedule

    instructions = (data.ROOT / "docs/P01_ROLES_HARNESS.md").read_text(encoding="utf-8")
    assert len(set(validate_schedule(instructions))) == 2
    for bad in ("push --harness", "首晨只发切换提示", "run --harness", "追加推送"):
        with pytest.raises(ValueError):
            validate_schedule(instructions.replace(bad, "旧任务"))
    doc = (data.ROOT / "docs/P01_ROLES_RELEASE.md").read_text(encoding="utf8")
    for expected in (
        "roles_preflight",
        "roles_sheet preview",
        "roles_sheet install",
        "roles_sheet verify",
    ):
        assert expected in doc
    assert (
        doc.index("roles_sheet preview")
        < doc.index("roles_sheet install")
        < doc.index("roles_sheet verify")
        < doc.index("盘中微博10分钟扫描")
    )


def test_install_no_external_calls_and_preserves_history(monkeypatch, tmp_path):
    import copy
    import re

    original = {
        sheet.SIGNALS: [
            ["基准日"],
            [PREV, "原市场", "旧股", A, "B", 7, 1, "行业", "", "", 10.95, "旧计划"],
        ],
        sheet.FUNNEL: [["基准日"], [PREV, "旧漏斗"]],
        sheet.POSITIONS: [["代码"], ["旧持仓"]],
        sheet.STRATEGY: [["项目"], ["旧版定义"]],
        sheet.TRADES: [["来源"], ["回测", PREV]],
        sheet.SHADOW: [["日期", "旧组"], [PREV, "旧影子"], ["口径"]],
        sheet.LIBRARY: [["编号"], ["说明"], ["A01"]],
        sheet.LOG: [["时间", "任务", "结果", "备注"], ["旧日志", "人工", "ok", "留存"]],
    }
    remote = copy.deepcopy(original)
    writes = []

    def fake(method, url, token, body=None):
        assert token == "fake"
        if method == "GET":
            title = url.split("/")[-1].split("!")[0]
            return {"data": {"valueRange": {"values": copy.deepcopy(remote[title])}}}
        assert method == "PUT"
        item = body["valueRange"]
        name, area = item["range"].split("!")
        start, col, end = re.fullmatch(r"A(\d+):([A-Z])(\d+)", area).groups()
        start, end = int(start) - 1, int(end)
        assert len(item["values"]) == end - start
        assert all(len(r) == ord(col) - 64 for r in item["values"])
        remote[name][start:end] = copy.deepcopy(item["values"])
        writes.append(name)
        return {"code": 0}

    def tabs(*a):
        return [
            dict(
                title=name,
                sheet_id=name,
                grid_properties=dict(column_count=26, row_count=400),
            )
            for name in sheet.TABS
        ]

    monkeypatch.setattr(sheet, "BACKUP", tmp_path / "saved.json")
    monkeypatch.setattr(sheet, "DEPLOYMENT", tmp_path)
    monkeypatch.setattr(sheet, "validated_orders", lambda: [["角色回放", PREV]])
    monkeypatch.setattr(sheet, "account", lambda *a: ({"derived": []}, "ok"))
    monkeypatch.setattr(sheet.fm, "cfg_token", lambda name: (name, "fake"))
    monkeypatch.setattr(sheet.fm, "api", fake)
    monkeypatch.setattr(sheet.fm, "list_tabs", tabs)
    wb = sheet.Workbook()
    assert wb.key == "p01"
    monkeypatch.setattr(sheet, "ROOT", tmp_path)
    with pytest.raises(ValueError, match="缺少迁移凭证"):
        wb.installed()
    preview = sheet.install(wb, preview=True)
    assert preview["preview"] and preview["capacity_checked"] == 8 and not writes
    wb.tabs[sheet.LOG]["grid_properties"]["row_count"] = 2
    for preview_only in (True, False):
        with pytest.raises(ValueError, match="容量不足"):
            sheet.install(wb, preview=preview_only)
        assert not writes
    wb.tabs[sheet.LOG]["grid_properties"]["row_count"] = 400
    assert sheet.equal(wb.backup()[sheet.SIGNALS], original[sheet.SIGNALS])
    report = sheet.install(wb)
    assert report["ok"] and report["replay"] == 1 and report["previous_backtest"] == 1
    assert set(writes) == set(sheet.TABS) and len(writes) == 8
    assert "历史不执行" in remote[sheet.SIGNALS][1][11]
    assert not any(r and r[0] == DAY for r in remote[sheet.SIGNALS])
    wb.installed()
    remote[sheet.SIGNALS].insert(1, [DAY, "预填计划"])
    with pytest.raises(ValueError, match="未归档"):
        sheet.verify(wb)
    remote[sheet.SIGNALS].pop(1)
    previous = remote[sheet.SIGNALS][1][11]
    remote[sheet.SIGNALS][1][11] = "旧计划"
    with pytest.raises(ValueError, match="历史记录"):
        sheet.verify(wb)
    remote[sheet.SIGNALS][1][11] = previous
    assert sheet.install(wb)["ok"] and len(writes) == 8
    remote[sheet.STRATEGY][1][1] = "人工更新"
    with pytest.raises(ValueError, match="拒绝"):
        sheet.install(wb)
    assert len(writes) == 8
    monkeypatch.setattr(sheet.fm, "list_tabs", lambda *a: tabs()[:-1])
    with pytest.raises(ValueError, match="页签不符"):
        sheet.Workbook()
