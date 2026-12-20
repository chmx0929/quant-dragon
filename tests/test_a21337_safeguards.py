"""新旧隔离、风险时点、报告持久化与本地回放。"""

import copy
from pathlib import Path
from shutil import copytree
import json
from datetime import datetime

import pandas as pd
import pytest

from config import a21337 as cfg
from online.a21337 import (
    archive,
    provider as src,
    risk,
    report,
    service,
    snapshot,
    preopen,
    portfolio as pf,
)

CODE = "000001.SZ"
DAY = "20261217"


def feed(**changes):
    return {
        **dict(day=DAY, through="20261218", phase="close", news=[], unlocks=[]),
        **changes,
    }


def seed(**changes):
    return {**dict(asof=cfg.ORIGIN, cases=[], windows=[], unlocks=[]), **changes}


def test_multiple_cases_and_evidence_asof():
    base = seed(
        cases=[
            [CODE, "20261201", "公司", "公司收到立案通知"],
            [CODE, "20261202", "股东", "股东收到立案通知"],
        ]
    )
    close = feed(news=[[CODE, DAY, "review", "公司收到行政处罚决定书"]])
    rows = risk.screen(close, seed=base, reviews=[])
    assert CODE in rows["blocked"] and len(rows["pending"]) == 2 and rows["closing"]
    reviews = [
        dict(code=CODE, id=k, known_at=DAY + "1959", source="核验原件", resolved=True)
        for k in rows["pending"]
    ]
    assert CODE in risk.screen(close, seed=base, reviews=reviews[:1])["blocked"]
    assert CODE not in risk.screen(close, seed=base, reviews=reviews)["blocked"]
    assert (
        CODE
        in risk.screen(feed(phase="morning", through=DAY), seed=base, reviews=reviews)[
            "blocked"
        ]
    )
    reviews[0]["source"] = ""
    with pytest.raises(src.InputError):
        risk.screen(close, seed=base, reviews=reviews)


def test_unlock_calendar_limits_and_future_announcements():
    raw = [
        [CODE, DAY, "20270117"],
        ["000002.SZ", DAY, "20270118"],
        ["000003.SZ", "20261218", "20270101"],
        ["000004.SZ", DAY, DAY],
        ["000005.SZ", DAY, "20270116"],
    ]
    start = seed(windows=[["000006.SZ", "20261218", "20270119"]])
    assert set(risk.screen(feed(unlocks=raw), seed=start, reviews=[])["blocked"]) == {
        CODE,
        "000005.SZ",
        "000006.SZ",
    }
    am = feed(phase="morning", through=DAY, unlocks=raw)
    assert set(risk.screen(am, seed=start, reviews=[])["blocked"]) == {
        "000004.SZ",
        "000005.SZ",
    }
    with pytest.raises(src.InputError):
        risk.screen(
            feed(news=[[CODE, "20261218", "case", "未来立案"]]), seed=start, reviews=[]
        )


@pytest.mark.parametrize(
    "title,expected",
    [
        ("公司及实际控制人收到证监会立案告知书", "case"),
        ("股东因民事诉讼被法院立案", ""),
        ("未被立案的说明", ""),
        ("股东尚未结案的立案调查进展公告", "case"),
        ("收到行政处罚决定书", "review"),
        ("部分解除限售股份上市流通提示", "unlock"),
    ],
)
def test_disclosure_types(title, expected):
    assert risk.categorise(title) == expected


def test_paged_query_rejects_repeated_pages(monkeypatch):
    pages = pd.DataFrame({"title": ["示例"] * 2000})
    monkeypatch.setattr(risk, "query", lambda *a, **kw: pages)
    with pytest.raises(src.InputError, match="重复分页"):
        risk.pages(object(), "anns_d", "title")


def test_same_calendar_gap_fails(monkeypatch):
    q = pd.DataFrame([dict(cal_date=DAY, is_open=1, pretrade_date="20261216")])
    monkeypatch.setattr(src, "query", lambda *a, **kw: q)
    with pytest.raises(src.InputError, match="日历"):
        src.calendar(object(), DAY)


class FakeSheets:
    def __init__(self):
        self.rows = []
        self.writes = 0

    def ensure_tab(self, *args, **kwargs):
        return "tab"

    def read(self, *args, **kwargs):
        return copy.deepcopy(self.rows)

    def api(self, action, url, token, payload):
        assert (
            action == "PUT"
            and "tab!A" + str(len(self.rows) + 1) + ":"
            in payload["valueRange"]["range"]
        )
        self.writes += 1
        self.rows.extend(payload["valueRange"]["values"])
        return {"code": 0}


def test_tables_append_and_retry_never_overwrites_or_duplicates():
    sheet = FakeSheets()
    args = [sheet, "token", "auth", "限价晨核2026", ["日期", "决定"]]
    report.append(*args, ["m1", "通过"])
    report.append(*args, ["m1", "通过"])
    report.append(*args, ["m2", "取消"])
    assert sheet.writes == 2 and sheet.rows[1:] == [["m1", "通过"], ["m2", "取消"]]
    with pytest.raises(src.InputError, match="冲突"):
        report.append(*args, ["m1", "新值"])
    sheet.rows[0] = ["手工记录"]
    with pytest.raises(src.InputError, match="表头"):
        report.append(*args, ["m3", "通过"])
    assert sheet.writes == 2


def test_no_foreign_workbook_or_preview(monkeypatch):
    from scripts import feishu_projects, feishu_merged

    monkeypatch.setattr(feishu_projects, "token", lambda project: "archived")
    monkeypatch.setattr(feishu_merged, "tenant_token", lambda: pytest.fail("不应联网"))
    for mode in ("model", "preview"):
        with pytest.raises(src.InputError):
            report.publish(
                dict(mode=mode, rule=cfg.RULE_PROFILE, sha256="a", kind="plan")
            )


def test_morning_never_changes_stock(monkeypatch, tmp_path):
    monkeypatch.setattr(cfg, "STATUS", "active")
    cal = dict(day="20261218", previous=DAY, next="20261221")
    master = pd.DataFrame(
        dict(name=["样例"], list_date=["20000101"], delist_date=[""]), index=[CODE]
    )
    last = dict(
        date=DAY,
        signal_day=DAY,
        next_day=cal["day"],
        account=pf.empty(),
        **decision(True, pf.empty()),
    )
    limits = pd.DataFrame(
        dict(pre_close=[10.0], down_limit=[9.0], up_limit=[11.0]), index=[CODE]
    )
    halt = pd.DataFrame(dict(suspend_timing=["09:30-10:30"]), index=[CODE])
    tables = {
        "stock_st": pd.DataFrame(index=["000002.SZ"]),
        "stk_limit": limits,
        "suspend_d": halt,
    }
    monkeypatch.setattr(src, "master", lambda *a: master)
    monkeypatch.setattr(src, "one_day", lambda pro, d, k, **kw: tables[k])
    monkeypatch.setattr(preopen, "refreshed", lambda pro, d, k, f: tables[k])
    data = feed(day=cal["day"], through=cal["day"], phase="morning")
    monkeypatch.setattr(risk, "load_risk", lambda *a: data)
    monkeypatch.setattr(risk, "screen", lambda r: dict(blocked=dict(r["news"])))
    assert not service.morning_check(None, cal, last, tmp_path)["approved"]
    tables["suspend_d"] = pd.DataFrame()
    assert service.morning_check(None, cal, last, tmp_path)["approved"]
    data["news"] = [(CODE, ["隔夜立案"])]
    denied = service.morning_check(None, cal, last, tmp_path)
    assert not denied["approved"] and denied["code"] == CODE
    data["news"] = []
    tables["stock_st"] = pd.DataFrame(index=[CODE])
    assert not service.morning_check(None, cal, last, tmp_path)["approved"]


def decision(open_trade, book):
    leg = cfg.BREAKOUT if not book["positions"] else cfg.LEADER
    orders = []
    if open_trade:
        orders.append(
            dict(
                code=CODE,
                name="样例",
                budget=book["cash"] * 0.5,
                cap_bp=leg.cap,
                exit=cfg.exit_terms(leg),
                offer=list(cfg.OFFER),
                branch=leg.name,
            )
        )
    return dict(
        side=leg.buy,
        exit_rule=leg.sell,
        hold_days=leg.hold,
        entry_cap_bp=leg.cap,
        orders=orders,
        branch=leg.name,
        code=CODE if orders else "",
        name="样例" if orders else "",
        has_buy=bool(orders),
        has_sell=any(p["exit_reason"] for p in book["positions"]),
        market_gate=True,
        market=dict(
            advance=0.51,
            above20=0.49 if leg == cfg.BREAKOUT else 0.54,
            market_vol=1.11,
            sentiment=71,
            limit_up=88,
        ),
        auction_source="test",
        funnel_ranking=1,
        funnel_momentum=1,
        top_code=CODE,
        top_name="样例",
        top_score=2.0,
        rank_score=2.0 if orders else None,
        momentum_pass=True if leg == cfg.LEADER else None,
        funnel_last="final" if orders else "momentum",
        funnel_stocks=[f"{CODE} 样例"],
        pending_count=0,
        rule_text="按冻结条件执行",
        reason="当日模拟",
        warning="",
        funnel_counts=dict(
            base=3000,
            allowed=2600,
            liquid=2500,
            group=1800,
            technical=820,
            market=820,
            final=len(orders),
        ),
    )


def history(tmp_path, monkeypatch):
    """独立目录内模拟 6 个连续交易日。禁止真实取数和写表。"""
    monkeypatch.setattr(cfg, "STATUS", "active")
    live = tmp_path / "live"
    cache = tmp_path / "cache"
    copytree(Path(__file__).parent / "fixtures/bridge", live)
    dates = [
        "20261217",
        "20261218",
        "20261221",
        "20261222",
        "20261223",
        "20261224",
        "20261225",
        "20261228",
    ]
    # 这里不伪造 v3 快照。只读原件作为 v4 日结的起点，真实快照由独立回放验收。
    replay = service.replay

    def replay_with_bridge(day, live, cache):
        if day == cfg.PREVIOUS_DAY:
            return archive.read(live, "plan", day)
        return replay(day, live, cache)

    monkeypatch.setattr(service, "replay", replay_with_bridge)

    def calendar(pro, d):
        idx = dates.index(d)
        return dict(day=d, previous=dates[idx - 1], next=dates[idx + 1])

    quotes = {
        # 第一天只生成意向。第二天早盘未达买价，日内穿过 9.99，日终触发次日退出。
        dates[1]: (10.0, 10.0, 10.0, 10.0, 10.0),
        dates[2]: (10.0, 10.02, 9.45, 9.50, 10.0),
        dates[3]: (8.55, 8.55, 8.55, 8.55, 9.50),
        dates[4]: (7.70, 7.70, 7.70, 7.70, 8.55),
        dates[5]: (6.93, 6.93, 6.93, 6.93, 7.70),
        dates[6]: (6.24, 6.65, 6.24, 6.48, 6.93),
    }

    def raw(d):
        op, hi, lo, cl, ref = quotes[d]
        return pd.DataFrame(
            [
                dict(
                    open=op,
                    high=hi,
                    low=lo,
                    close=cl,
                    pre_close=ref,
                    adj_factor=1.0,
                    up_limit=int(round(ref * 110)) / 100,
                    down_limit=int(round(ref * 90)) / 100,
                    st=False,
                    halted=False,
                )
            ],
            index=[CODE],
        )

    def batch(pro, cal, cache, *, previous=None):
        d = cal["day"]
        return snapshot.Inputs(
            {d: raw(d)}, None, {}, {}, dict(matched=[CODE]), "fixture"
        )

    def calculate(cal, inputs, book, *, history):
        want = not book["positions"]
        d = decision(want, book)
        d.update(
            history=history,
            budget_bp=5000,
            rolling_return=None,
            first_ma5=5.0,
            factors={"ma5": 5.0},
        )
        return d, {}, {}

    def refreshed(pro, d, k, fields):
        assert "open," not in fields and k in ("stock_st", "stk_limit")
        return (
            pd.DataFrame(index=["000002.SZ"])
            if k == "stock_st"
            else raw(d)[["pre_close", "up_limit", "down_limit"]]
        )

    monkeypatch.setattr(src, "calendar", calendar)
    monkeypatch.setattr(
        src,
        "master",
        lambda *a: pd.DataFrame(
            dict(name=["样例"], list_date=["20140101"], delist_date=[""]), index=[CODE]
        ),
    )
    monkeypatch.setattr(src, "one_day", lambda *a, **kw: pd.DataFrame())
    monkeypatch.setattr(preopen, "refreshed", refreshed)
    monkeypatch.setattr(
        risk,
        "load_risk",
        lambda pro, cal, phase, cache, codes: feed(
            day=cal["day"],
            through=cal["day"],
            phase=phase,
            manual_reviews=[],
            issuer=dict(
                code=codes[0], day=cal["day"], announcements=0, news=[], unlocks=[]
            ),
        ),
    )
    monkeypatch.setattr(risk, "screen", lambda *a: dict(blocked={}))
    monkeypatch.setattr(snapshot, "collect", batch)
    monkeypatch.setattr(snapshot, "calculate", calculate)
    monkeypatch.setattr(src, "client", lambda: pytest.fail("不允许请求市场数据"))

    def confirmed(record):
        # Simulate a successful table read-back without connecting to Feishu.
        assert report.tables(record)

    def invoke(kind, day, clock=None, publish=confirmed):
        hour = 9 if kind == "morning" else 20
        now = datetime.strptime(day, "%Y%m%d").replace(hour=hour, tzinfo=src.SH)
        return service.execute(
            kind,
            day,
            pro=object(),
            cache=cache,
            live=live,
            now=clock or (lambda: now),
            publish=publish,
        )

    return dates, invoke, live


def test_lifecycle_retry_sale_deferrals_and_reentry(tmp_path, monkeypatch):
    dates, invoke, live = history(tmp_path, monkeypatch)
    receipts = []
    closes = []
    for i in range(1, 7):
        d = dates[i]
        receipt = invoke("morning", d)
        assert invoke("morning", d) == receipt
        receipts.append(receipt)
        plan = invoke("plan", d)
        assert invoke("plan", d) == plan
        closes.append(plan)
        assert plan["morning_sha256"] == receipt["sha256"]
        assert len(report.tables(plan)) == 3 and len(report.tables(receipt)) == 1
        for tab in report.tables(plan) + report.tables(receipt):
            sheet = FakeSheets()
            for _ in range(2):
                report.append(sheet, "token", "auth", *tab)
            assert sheet.writes == 1
    assert archive.inspect_chain(live) == dict(
        verified_plans=7,
        verified_mornings=7,
        last_plan=dates[6],
        confirmed_dispatches=5,
    )
    assert not receipts[0]["approved"] and not closes[0]["events"]
    assert "成交额比" in report.summary(closes[0]) and "同群标签" in report.summary(
        closes[0]
    )
    assert "情绪 71" in report.summary(closes[1]) and "涨停 88" in report.summary(
        closes[1]
    )
    assert "09:23" in report.summary(receipts[1]) and "9.99 元" in report.instructions(
        receipts[1]
    )
    assert "09:23" not in report.summary(receipts[0])
    assert "100 万股" in report.instructions(receipts[1])
    assert "余股一次申报" in report.instructions(receipts[2])
    assert "3000 → 2600 → 2500 → 1800 → 820 → 820 → 1 → 1 → 1" in report.summary(
        closes[0]
    )
    assert (
        receipts[1]["decisions"][0]["limit_fen"] == 999
        and closes[1]["events"][0]["price"] == 9.99
    )
    assert closes[1]["branch"] == cfg.LEADER.name
    assert closes[1]["account"]["positions"][0]["branch"] == cfg.BREAKOUT.name
    assert closes[1]["account"]["positions"][0]["exit_reason"] == "收盘回撤"
    assert closes[1]["has_sell"] and closes[1]["account"]["closed"] == 0
    assert all(not p["has_buy"] for p in closes[1:5])
    assert [r["exits"][0]["limit_fen"] for r in receipts[2:]] == [855, 770, 693, 624]
    assert [p["events"][0]["kind"] for p in closes[2:]] == [
        "延卖",
        "延卖",
        "延卖",
        "模型卖出",
    ]
    assert closes[5]["account"]["nav"] == pytest.approx(0.5 + 0.5 * 6.24 / 9.99)
    assert closes[5]["has_buy"] and not closes[5]["has_sell"]
    assert closes[5]["account"]["won"] == 0 and closes[5]["account"]["closed"] == 1


def test_morning_cutoff_and_missing_receipt_do_not_simulate_fills(
    tmp_path, monkeypatch
):
    dates, invoke, live = history(tmp_path, monkeypatch)
    invoke("plan", dates[1])
    ticks = iter(
        [
            datetime(2026, 12, 21, 9, tzinfo=src.SH),
            datetime(2026, 12, 21, 9, 23, tzinfo=src.SH),
        ]
    )
    with pytest.raises(src.InputError, match="两分钟"):
        invoke("morning", dates[2], clock=lambda: next(ticks))
    assert not archive.address(live, "morning", dates[2]).exists()
    result = invoke("plan", dates[2])
    assert result["events"][0]["kind"] == "取消" and result["account"] == pf.empty()
    assert "无晨核" in result["warning"]
    assert archive.inspect_chain(live)["verified_mornings"] == 1


def test_offline_snapshot_and_handoff_do_not_touch_live_data():
    if not all(
        p.exists()
        for p in [
            src.CACHE / "snapshot/20261216/manifest.json",
            src.LIVE / "plan_20261216.json",
        ]
    ):
        pytest.skip("缺少本机收盘离线材料")
    before = (src.LIVE / "plan_20261216.json").read_bytes()
    prior = archive.handoff(src.LIVE)
    assert not prior["has_buy"] and not prior["has_sell"]
    cal, inputs = snapshot.reopen(src.CACHE, cfg.ORIGIN)
    result, groups, risks = snapshot.calculate(cal, inputs, pf.empty())
    assert result["funnel_counts"]["base"] == len(groups) == 3048
    assert result["funnel_counts"]["allowed"] == 2665
    assert not result["market_gate"] and result["risk_count"] == len(risks["blocked"])
    assert all(code not in item["peers"] for code, item in groups.items())
    assert (src.LIVE / "plan_20261216.json").read_bytes() == before


def test_notices_restart_from_boundary_code_and_fail_on_gap(monkeypatch):
    # Full page cuts one issuer in the middle. At its next appearance the row order has changed.
    initial = pd.DataFrame(
        {"ts_code": ["600001.SH"] * 1997 + [CODE] * 3, "title": list(range(2000))}
    )
    end = pd.DataFrame({"ts_code": [CODE] * 4, "title": [2000, 1999, 1997, 1998]})
    calls = []

    def query(*a, **kw):
        calls.append(kw["offset"])
        return initial if not kw["offset"] else end

    monkeypatch.setattr(risk, "query", query)
    page = risk.pages(None, "anns_d", "ts_code,title")
    assert calls == [0, 1997] and len(page) == page.title.nunique() == 2001
    end.at[0, "ts_code"] = "600002.SH"
    with pytest.raises(src.InputError, match="跨页代码"):
        risk.pages(None, "anns_d", "ts_code,title")


def test_monday_refreshes_friday_even_when_an_old_snapshot_exists(
    tmp_path, monkeypatch
):
    visits = []

    def fetch(pro, d):
        visits.append(d)
        return dict(
            day=d,
            source_rows=1,
            news=[[CODE, d, "case", "晚到公告"]] if d == "20261218" else [],
        )

    cache = tmp_path / "notices"
    stale = dict(day="20261218", source_rows=1, news=[])
    src.store(cache / "20261218.json", {**stale, "sha256": risk._digest(stale)})
    monkeypatch.setattr(risk, "disclosures", fetch)
    monkeypatch.setattr(risk, "releases", lambda *a: [])
    cal = dict(day="20261221", previous="20261218", next="20261222")
    data = risk.load_risk(object(), cal, "morning", tmp_path)
    assert visits[-4:] == ["20261218", "20261219", "20261220", "20261221"]
    # 切换日的两份观测必须并存，晚到公告只进入 GH45 的滚动缓存。
    assert not json.loads((cache / "20261218.json").read_bytes())["news"]
    updated = tmp_path / "gh45" / "notices" / "20261218.json"
    assert json.loads(updated.read_bytes())["news"][0][0] == CODE
    assert CODE in risk.screen(data, seed=seed(), reviews=[])["blocked"]


def test_sync_uses_stored_morning_proof_only(tmp_path, monkeypatch):
    dates, invoke, live = history(tmp_path, monkeypatch)
    invoke("plan", dates[1])
    receipt = invoke("morning", dates[2])

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 21, 15, tzinfo=tz)

    monkeypatch.setattr(service, "datetime", Clock)
    calls = []
    cache = tmp_path / "cache"

    def publish():
        return service.sync("morning", dates[2], calls.append, live=live, cache=cache)

    assert publish()["mode"] == "audit" and calls == [receipt]
    snapshot_path = cache / "morning" / (dates[2] + ".json")
    src.store(snapshot_path, {"day": dates[2]})
    with pytest.raises(src.InputError, match="晨间快照"):
        publish()
    with pytest.raises(src.InputError, match="晨间快照"):
        invoke("morning", dates[2])
    with pytest.raises(src.InputError, match="晨间快照"):
        invoke("plan", dates[2])
    assert calls == [receipt] and not archive.address(live, "plan", dates[2]).exists()


def test_timestamp_check_prevents_backdating_even_with_new_digest(
    tmp_path, monkeypatch
):
    dates, invoke, live = history(tmp_path, monkeypatch)
    invoke("plan", dates[1])
    receipt = invoke("morning", dates[2])
    receipt["created_at"] = "2026-12-21T09:23:00+08:00"
    receipt.pop("sha256")
    src.store(
        archive.address(live, "morning", dates[2]),
        {**receipt, "sha256": archive.hash_record(receipt)},
    )
    with pytest.raises(src.InputError, match="生成时间"):
        archive.inspect_chain(live)


def test_same_day_sync_requires_explicit_kind_and_existing_record(monkeypatch):
    from online.a21337 import cli

    monkeypatch.setattr(
        report, "publish", lambda *_: pytest.fail("invalid sync must not publish")
    )
    for args in (
        ["sync"],
        ["sync", "--date", DAY],
        ["sync", "--kind", "morning"],
        ["sync", "--kind", "plan", "--date", DAY, "--harness"],
        ["run", "--kind", "plan"],
    ):
        with pytest.raises(SystemExit):
            cli.main(args)


def test_replay_and_sync_cannot_be_used_to_generate_live_orders(monkeypatch):
    from online.a21337 import cli
    from online.a21337.gh45 import report, service

    published = []
    monkeypatch.setattr(report, "publish", published.append)
    monkeypatch.setattr(
        service, "execute", lambda *a, **kw: pytest.fail("no re-evaluation")
    )

    def restore(kind, day, publisher):
        assert kind == "plan" and day == DAY
        publisher({"source": "existing"})
        return dict(mode="audit")

    monkeypatch.setattr(service, "sync", restore)
    assert cli.main(["sync", "--kind", "plan", "--date", DAY, "--json"]) == 0
    assert published == [{"source": "existing"}]


def test_long_halt_prior_mark_is_strictly_historical_and_not_a_quote():
    from online.a21337 import anchors

    days = (
        pd.bdate_range("2026-05-01", periods=cfg.HISTORY_DAYS)
        .strftime("%Y%m%d")
        .tolist()
    )
    raw = {day: pd.DataFrame(dict(close=[float("nan")]), index=[CODE]) for day in days}
    master = pd.DataFrame(dict(list_date=["20080203"], delist_date=[""]), index=[CODE])
    seen = {}

    class Data:
        def daily(self, **opts):
            seen.update(opts)
            return pd.DataFrame([dict(ts_code=CODE, trade_date="20250103", close=9.8)])

        def adj_factor(self, **opts):
            assert opts["trade_date"] == "20250103" and opts["ts_code"] == CODE
            return pd.DataFrame(
                [dict(ts_code=CODE, trade_date="20250103", adj_factor=1.7)]
            )

    cal = dict(sessions=days)
    prior = anchors.collect(Data(), cal, raw, master)
    assert seen["limit"] == 1 and seen["end_date"] < days[0]
    assert prior[CODE]["close"] == 9.8 and prior[CODE]["adj_factor"] == 1.7
    assert all(frame.close.isna().all() for frame in raw.values())
    with pytest.raises(src.InputError, match="错日"):
        anchors.validate(
            [CODE], {CODE: {**prior[CODE], "last_trade": days[0]}}, days[0], master
        )
    with pytest.raises(src.InputError, match="清单"):
        anchors.validate([CODE], {}, days[0], master)
    raw[days[-42]].loc[CODE, "close"] = 10.2
    assert anchors.collect(None, cal, raw, master) == {}


def test_decline_pseudo_limit_on_relisting():
    limits = pd.DataFrame(
        dict(pre_close=[10.0], up_limit=[1000000.0], down_limit=[0.01]), index=[CODE]
    )
    master = pd.DataFrame(
        dict(name=["样例"], list_date=["20140101"], delist_date=[""]), index=[CODE]
    )
    item = preopen.order_check(
        dict(code=CODE, name="样例", budget=0.5, cap_bp=0),
        DAY,
        master,
        pd.DataFrame(),
        limits,
        pd.DataFrame(),
        {},
    )
    assert not item["approved"] and "限价" in item["reasons"][0]


def test_published_late_is_never_reported_as_a_fresh_buy(tmp_path, monkeypatch):
    dates, invoke, live = history(tmp_path, monkeypatch)
    invoke("plan", dates[1])
    now = datetime(2026, 12, 21, 9, 20, tzinfo=src.SH)
    rows = []

    def remote(data):
        nonlocal now
        rows.append(data["sha256"])
        now = now.replace(minute=23)

    with pytest.raises(src.InputError, match="禁止迟发"):
        invoke("morning", dates[2], clock=lambda: now, publish=remote)
    assert rows == [archive.read(live, "morning", dates[2])["sha256"]]
    with pytest.raises(src.InputError, match="截止"):
        invoke("morning", dates[2], clock=lambda: now, publish=remote)
    assert len(rows) == 1
    assert not archive.dispatch_path(live, dates[2]).exists()
    plan = invoke("plan", dates[2])
    assert plan["dispatch_sha256"] is None
    assert plan["events"][0]["kind"] == "取消" and plan["account"] == pf.empty()
    assert "缺截止前发布回读凭据" in report.summary(plan)


def test_scheduler_cannot_turn_into_a_preview_or_history(monkeypatch):
    from online.a21337 import cli

    monkeypatch.setattr(
        service, "execute", lambda *a, **kw: pytest.fail("no publication")
    )
    for flags in (
        ["run", "--harness", "--dry-run"],
        ["push", "--harness", "--no-feishu"],
        ["run", "--harness", "--replay", "--date", "20261216"],
        ["push", "--harness", "--date", "20261217"],
    ):
        with pytest.raises(SystemExit):
            cli.main(flags)


def test_old_case_overlays_only_after_handoff_and_never_auto_closes(monkeypatch):
    defaults = {
        "risk": seed(),
        "prior": dict(
            type="historical_pending",
            through=cfg.ORIGIN,
            asof=cfg.ORIGIN,
            pending=[[CODE, "20120417", "公司立案调查公告"]],
        ),
    }
    monkeypatch.setattr(risk, "resource", lambda k: defaults[k])
    old = feed(day=cfg.ORIGIN, through=cfg.PREVIOUS_DAY)
    assert not risk.screen(old, reviews=[])["pending"]
    today = feed(news=[[CODE, DAY, "review", "收到行政处罚决定书"]])
    info = risk.screen(today, reviews=[])
    case_id = next(iter(info["pending"]))
    assert info["blocked"] == {CODE: ["历史调查待核"]}
    proof = dict(
        id=case_id,
        code=CODE,
        known_at=DAY + "0901",
        source="核验原案编号与结案原件",
        resolved=True,
    )
    assert risk.screen(today, reviews=[proof])["blocked"] == {}
    assert (
        risk.screen(feed(phase="morning", through=DAY), reviews=[proof])["blocked"]
        == info["blocked"]
    )


def test_unrelated_corporate_filing_cannot_hide_a_real_unlock():
    assert risk.live_category("关于公司名称工商变更登记完成的公告") == ""
    assert risk.live_category("关于商务部对进口商品反倾销立案调查的公告") == ""
    assert (
        risk.live_category("关于工商变更登记完成及限售股份上市流通的公告") == "unlock"
    )
    assert risk.live_category("关于限制性股票授予登记完成的公告") == "unlock"
    assert risk.live_category("关于公司收到证监会立案告知书的公告") == "case"


@pytest.mark.parametrize(
    "title",
    [
        "关于解除股份限售的提示性公告",
        "股改限售流通股上市公告",
        "关于首次公开发行部分战略配售股份上市流通的提示性公告",
        "非公开发行有限售条件的股份流通上市",
        "关于限制性股票解锁暨上市公告",
        "关于公司解 锁 暨 上 市事宜的说明",
    ],
)
def test_alternative_vesting_title_orders(title):
    assert risk.live_category(title) == "unlock"


def test_one_headline_cannot_release_an_unrelated_inquiry_or_two_subjects():
    mixed = "关于公司收到证监会立案告知书暨限制性股票解除限售的公告"
    tags = risk.active_categories(mixed)
    assert sorted(tags) == ["case", "unlock"]
    info = feed(news=[[CODE, DAY, tag, mixed] for tag in tags])
    items = risk.screen(info, seed=seed(), reviews=[])["pending"]
    assert len(items) == 2
    rows = {
        v[-1]: dict(
            id=k,
            code=CODE,
            source="窗口已核",
            known_at=DAY + "1930",
            windows=[["20280201", "20280210"]],
        )
        for k, v in items.items()
    }
    limited = risk.screen(info, seed=seed(), reviews=[rows["限售"]])
    assert limited["blocked"][CODE] == ["新增立案"]
    with pytest.raises(src.InputError, match="仅限售"):
        risk.screen(info, seed=seed(), reviews=[rows[""]])
    with pytest.raises(src.InputError, match="重复"):
        risk.screen(info, seed=seed(), reviews=[rows["限售"]] * 2)


def test_same_day_separate_company_and_subsidiary_numbers():
    active = feed(
        news=[
            [CODE, DAY, "case", "公司收到行政处罚事先告知书（58号）"],
            [CODE, DAY, "case", "子公司收到行政处罚事先告知书（60号）"],
            [CODE, DAY, "review", "公司收到58号事项结案通知书"],
        ]
    )
    items = risk.screen(active, seed=seed(), reviews=[])["pending"]
    key = next(k for k, r in items.items() if "58号" in r[2])
    material = dict(
        id=key,
        code=CODE,
        known_at=DAY + "1900",
        source="原件仅列母公司58号",
        resolved=True,
    )
    remaining = risk.screen(active, seed=seed(), reviews=[material])
    assert len(remaining["pending"]) == 1 and CODE in remaining["blocked"]
    assert "60号" in next(iter(remaining["pending"].values()))[2]


def test_cancellation_or_pledge_cannot_override_a_real_listing():
    assert not risk.live_category("关于限制性股票回购注销登记完成的公告")
    assert not risk.live_category("关于股东解除质押部分限售股份的公告")
    assert (
        risk.live_category("关于回购注销登记完成暨限售股份上市流通的公告") == "unlock"
    )


@pytest.mark.parametrize("side", ["risk", "price", "trading", "exit"])
def test_review_recomputes_receipt_from_inputs_even_with_rewritten_checksum(
    tmp_path, monkeypatch, side
):
    dates, invoke, live = history(tmp_path, monkeypatch)
    invoke("plan", dates[1])
    receipt = invoke("morning", dates[2])
    if side == "exit":
        invoke("plan", dates[2])
        receipt = invoke("morning", dates[3])
    cache = tmp_path / "cache"
    preopen.verify(cache, receipt)
    path = cache / "morning" / (receipt["date"] + ".json")
    source = json.loads(path.read_bytes())
    if side == "risk":
        source["risks"]["blocked"][CODE] = ["未办结调查"]
    elif side == "price":
        source["limits"][0]["pre_close"] += 0.01
    elif side == "trading":
        source["st"] = [dict(ts_code=CODE)]
    else:
        source["halt"] = [dict(ts_code=CODE, suspend_timing="09:30-11:30")]
    src.store(path, source)
    with pytest.raises(src.InputError, match="重现"):
        preopen.verify(cache, dict(receipt, preopen_sha256=archive.hash_record(source)))


def test_slow_evidence_review_cannot_seal_late_trade(tmp_path, monkeypatch):
    dates, invoke, live = history(tmp_path, monkeypatch)
    invoke("plan", dates[1])
    now = datetime(2026, 12, 21, 9, 22, 59, tzinfo=src.SH)
    real = preopen.verify

    def delayed(*args):
        nonlocal now
        real(*args)
        now = now.replace(minute=23, second=0)

    monkeypatch.setattr(preopen, "verify", delayed)
    with pytest.raises(src.InputError, match="截止"):
        invoke(
            "morning",
            dates[2],
            clock=lambda: now,
            publish=lambda x: pytest.fail("不应发布"),
        )
    assert not archive.address(live, "morning", dates[2]).exists()


def test_empty_or_repeated_key_blocks_even_an_idempotent_write():
    sheet = FakeSheets()
    args = [sheet, "token", "auth", "限价晨核2026", ["日期", "决定"]]
    report.append(*args, ["m1", "通过"])
    sheet.rows.insert(1, ["", ""])
    with pytest.raises(src.InputError, match="空行"):
        report.append(*args, ["m1", "通过"])
    sheet.rows[1] = ["m1", "通过"]
    with pytest.raises(src.InputError, match="重复"):
        report.append(*args, ["m2", "通过"])
    assert sheet.writes == 1


def test_offline_audit_is_read_only_when_only_handoff_exists(tmp_path, monkeypatch):
    from online.a21337 import cli

    _, _, live = history(tmp_path, monkeypatch)
    before = list(live.rglob("*"))
    result = service.audit(live=live, cache=tmp_path / "cache")
    assert (
        result["replayed"] == 1
        and result["held"] == []
        and result["last_plan"] == cfg.PREVIOUS_DAY
    )
    assert result["performance"]["total"]["trading_days"] == 1
    assert result["performance"]["annual"]["2026"]["cumulative_return"] == 0
    assert result["pending_morning"] is None
    assert list(live.rglob("*")) == before and not (tmp_path / "cache").exists()
    with pytest.raises(SystemExit):
        cli.main(["audit", "--harness"])


@pytest.mark.parametrize("n", [0, 3, 7, 8, 14, 24, 38])
def test_unlock_pagination_never_drops_a_late_stock_or_repeats_holders(monkeypatch, n):
    fields = "ts_code,ann_date,float_date,float_ratio"
    raw = pd.DataFrame(
        [
            [CODE if k + 1 == n else "688797.SH", DAY, "20261224", 0.01]
            for k in range(n)
        ],
        columns=fields.split(","),
    )
    calls = []

    def get(pro, api, f, *, limit, offset, **kw):
        assert api == "share_float"
        calls.append((limit, offset))
        return raw.iloc[offset : offset + limit].reset_index(drop=True)

    monkeypatch.setattr(risk, "query", get)
    data = risk.float_pages(None, fields, widths=(8, 6), overlap=2)
    pd.testing.assert_frame_equal(data, raw)
    assert {v[0] for v in calls} == ({8, 6} if n >= 8 else {8})


@pytest.mark.parametrize("bad", ["seam", "identity", "repeated"])
def test_unlock_pagination_rejects_inconsistent_evidence(monkeypatch, bad):
    fields = "ts_code,ann_date,float_date,float_ratio"
    complete = pd.DataFrame(
        [[f"600{k:03d}.SH", DAY, "20261228", 0.01] for k in range(18)],
        columns=fields.split(","),
    )

    def get(pro, api, f, *, limit, offset, **kw):
        if bad == "repeated":
            offset = 0
        frame = complete.iloc[offset : offset + limit].reset_index(drop=True).copy()
        if bad == "seam" and offset == 6:
            frame.loc[0, "ts_code"] = "600999.SH"
        if bad == "identity" and limit == 6 and offset == 0:
            frame.loc[0, "ann_date"] = "20261012"
        return frame

    monkeypatch.setattr(risk, "query", get)
    with pytest.raises(src.InputError, match="解禁"):
        risk.float_pages(None, fields, widths=(8, 6), overlap=2)


def test_release_window_filters_by_day_before_limiting_new_positions(monkeypatch):
    fields = "ts_code,ann_date,float_date,float_ratio"
    records = [["688797.SH", DAY, "20261228", 0.01]] * 10097 + [
        [CODE, DAY, "20261228", 0.04]
    ]
    stock = pd.DataFrame(records, columns=fields.split(","))

    def get(pro, api, f, *, limit, offset, start_date, end_date, **kw):
        assert start_date <= end_date
        frame = stock[stock.float_date.between(start_date, end_date)]
        return frame.iloc[offset : offset + limit].reset_index(drop=True)

    monkeypatch.setattr(risk, "query", get)
    assert risk.releases(None, "20261217", "20270117") == [(CODE, DAY, "20261228")]


def test_single_issuer_can_only_add_a_veto_and_never_use_a_future_date(monkeypatch):
    def query(pro, api, fields, **kw):
        assert kw["ts_code"] == CODE and "open" not in fields
        if api == "anns_d":
            rows = [[CODE, DAY, "收到中国证监会立案告知书", ""]]
        else:
            rows = [[CODE, DAY, "20270112", 0.01], [CODE, "20261218", "20270114", 0.02]]
        return pd.DataFrame(rows, columns=fields.split(","))

    monkeypatch.setattr(risk, "query", query)
    extra = risk.issuer_check(None, CODE, DAY)
    assert extra["unlocks"] == [(CODE, DAY, "20270112")]
    assert extra["news"][0][2] == "case"
    one = feed(
        phase="morning", through=DAY, news=[(CODE, DAY, "unlock", "限售股上市流通")]
    )
    merged = risk.merge_issuer(one, extra)
    assert len(merged["news"]) == 2 and len(one["news"]) == 1
    blocked = risk.screen(merged, seed=seed(), reviews=[])["blocked"][CODE]
    assert set(blocked) == {"新增立案", "临近解禁", "限售公告待核"}
    assert risk.merge_issuer(merged, extra) == merged
    with pytest.raises(src.InputError, match="其他证券"):
        risk.merge_issuer(one, dict(extra, code="600000.SH"))
    with pytest.raises(src.InputError, match="时点"):
        risk.merge_issuer(feed(), extra)


def test_issuer_source_cannot_return_a_different_stock_or_newer_headline(monkeypatch):
    def query(pro, api, fields, **kw):
        return pd.DataFrame(
            [["600000.SH", "20261218", "收到立案告知书", ""]], columns=fields.split(",")
        )

    monkeypatch.setattr(risk, "query", query)
    with pytest.raises(src.InputError, match="单股公告"):
        risk.issuer_check(None, CODE, DAY)


@pytest.mark.parametrize(
    "updates,invalid",
    [
        ({"low": 9.49}, True),
        ({"high": 10.51}, True),
        ({"pre_close": 9.5}, True),
        ({}, False),  # 合法的 5% 价格边界与 ST 资格是两个独立字段
        ({"down_limit": 9.0, "up_limit": 11.0}, False),
        ({"down_limit": 0.01, "up_limit": 1000000.0}, False),
    ],
)
def test_daily_bands_apply_to_signal_and_account(updates, invalid):
    quote = dict(
        open=10.0,
        close=10.0,
        high=10.5,
        low=9.5,
        pre_close=10.0,
        up_limit=10.5,
        down_limit=9.5,
        adj_factor=1.0,
        halted=False,
        st=False,
    )
    row = pd.DataFrame([{**quote, **updates}], index=[CODE])
    from online.a21337 import model
    from types import SimpleNamespace

    panel = SimpleNamespace(
        codes=row.index.to_numpy(),
        valid=row.close.notna().to_numpy() & (row.up_limit.to_numpy() < 99999),
    )
    conflicts = model.price_conflicts(
        panel,
        *(
            row[key].to_numpy()
            for key in ("pre_close", "low", "high", "down_limit", "up_limit")
        ),
    )
    if invalid:
        assert conflicts == (CODE,)
        with pytest.raises(src.InputError, match="超出"):
            pf.quote(row.iloc[0])
    else:
        assert not conflicts
        filled = pf.quote(row.iloc[0])
        assert pf.bounded(filled) == (filled["up_limit"] < 9999900)


def failed_publish(record):
    raise OSError("模拟写表回读失败")


def test_no_late_repair_can_backdate_a_morning_receipt(tmp_path, monkeypatch):
    dates, invoke, live = history(tmp_path, monkeypatch)
    invoke("plan", dates[1])
    day = dates[2]
    with pytest.raises(OSError):
        invoke("morning", day, publish=failed_publish)
    record = archive.read(live, "morning", day)
    assert record["approved"] and archive.dispatch(live, day, record) is None

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 21, 12, tzinfo=tz)

    monkeypatch.setattr(service, "datetime", Clock)
    written = []
    result = service.sync(
        "morning", day, written.append, live=live, cache=tmp_path / "cache"
    )
    assert result["mode"] == "audit" and written == [record]
    assert archive.dispatch(live, day, record) is None
    plan = invoke("plan", day)
    assert plan["account"] == pf.empty() and plan["events"][0]["kind"] == "取消"
    assert not plan["dispatch_sha256"]
    assert plan["morning_sha256"] == record["sha256"]
    assert archive.inspect_chain(live)["verified_plans"] == 3


def test_timely_publication_retry_is_idempotent_and_linked(tmp_path, monkeypatch):
    dates, invoke, live = history(tmp_path, monkeypatch)
    invoke("plan", dates[1])
    day = dates[2]
    with pytest.raises(OSError):
        invoke("morning", day, publish=failed_publish)
    on_time = datetime(2026, 12, 21, 9, 22, tzinfo=src.SH)
    record = invoke("morning", day, clock=lambda: on_time)
    proof = archive.dispatch_path(live, day)
    first = proof.read_bytes()
    assert invoke("morning", day, clock=lambda: on_time.replace(second=44)) == record
    assert first == proof.read_bytes()
    plan = invoke("plan", day)
    assert plan["dispatch_sha256"] == json.loads(first)["sha256"]
    assert plan["events"][0]["kind"] == "模型买入"
    assert archive.inspect_chain(live)["verified_plans"] == 3
    proof.unlink()
    with pytest.raises(src.InputError, match="摘要"):
        archive.inspect_chain(live)


@pytest.mark.parametrize("field", ["confirmed_at", "morning_sha256", "fingerprint"])
def test_dispatch_validates_source_clock_and_digest(tmp_path, monkeypatch, field):
    dates, invoke, live = history(tmp_path, monkeypatch)
    invoke("plan", dates[1])
    day = dates[2]
    receipt = invoke("morning", day)
    path = archive.dispatch_path(live, day)
    edited = json.loads(path.read_bytes())
    edited.pop("sha256")
    edited[field] = "2026-12-21T09:23:00+08:00" if field == "confirmed_at" else "0" * 64
    src.store(path, {**edited, "sha256": archive.hash_record(edited)})
    with pytest.raises(src.InputError, match="发布回读"):
        archive.dispatch(live, day, receipt)
    with pytest.raises(src.InputError, match="发布回读"):
        invoke("plan", day)
    assert not archive.address(live, "plan", day).exists()


def test_sell_remains_pending_when_release_failed_on_unlocked_day(
    tmp_path, monkeypatch
):
    dates, invoke, _ = history(tmp_path, monkeypatch)
    for d in dates[1:6]:
        invoke("morning", d)
        invoke("plan", d)
    with pytest.raises(OSError):
        invoke("morning", dates[6], publish=failed_publish)
    final = invoke("plan", dates[6])
    assert (
        final["dispatch_sha256"] is None and final["has_sell"] and not final["has_buy"]
    )
    assert final["events"][0]["kind"] == "延卖"
    assert (
        final["account"]["closed"] == 0
        and final["account"]["positions"][0]["code"] == CODE
    )


def test_no_feishu_is_ineligible_for_actionable_mornings(tmp_path, monkeypatch):
    dates, invoke, live = history(tmp_path, monkeypatch)
    invoke("plan", dates[1])
    with pytest.raises(src.InputError, match="不能跳过飞书"):
        invoke("morning", dates[2], publish=None)
    assert not archive.address(live, "morning", dates[2]).exists()
    record = invoke("morning", dates[2])
    assert archive.dispatch(live, dates[2], record)
    with pytest.raises(src.InputError, match="不能跳过飞书"):
        invoke("morning", dates[2], publish=None)


@pytest.mark.parametrize("lost_reply", ["none", "timely_retry", "buy", "sell"])
def test_publication_to_full_offline_audit_across_price_locks(
    tmp_path, monkeypatch, lost_reply
):
    """Simulate a successful remote PUT followed by a missing acknowledgement."""
    from scripts import feishu_merged as fm, feishu_projects

    dates, invoke, live = history(tmp_path, monkeypatch)
    cache = tmp_path / "cache"
    tabs = {}
    sends = []
    lost = {}
    disrupted = {"none": 0, "timely_retry": 2, "buy": 2, "sell": 6}[lost_reply]

    def reopen(folder, day):
        assert folder == cache
        cal = src.calendar(None, day)
        return cal, snapshot.collect(None, cal, folder)

    def get_tab(token, auth, name, index):
        assert token == report.WORKBOOK and auth == "offline"
        assert name.endswith("2026") and index == 1
        tabs.setdefault(name, [])
        return name

    def fetch(tab, token, auth, ncol, nrow):
        assert token == report.WORKBOOK and auth == "offline"
        return copy.deepcopy(tabs[tab])

    def put(action, url, auth, payload):
        assert action == "PUT" and auth == "offline" and report.WORKBOOK in url
        block = payload["valueRange"]
        tab, area = block["range"].split("!")
        sends.append(tab)
        start = int(area.split(":")[0][1:])
        if start == 1:
            # 选股漏斗只保留最新基准日：整页替换（含清掉旧期尾部行）。
            tabs[tab] = copy.deepcopy(block["values"])
        else:
            assert start == len(tabs[tab]) + 1
            tabs[tab].extend(copy.deepcopy(block["values"]))
        if lost.pop(tab, False):
            raise TimeoutError("离线演练，写入后丢失应答")
        return {"code": 0}

    monkeypatch.setattr(snapshot, "reopen", reopen)
    monkeypatch.setattr(src, "LIVE", live)
    monkeypatch.setattr(feishu_projects, "token", lambda _: report.WORKBOOK)
    monkeypatch.setattr(fm, "tenant_token", lambda: "offline")
    monkeypatch.setattr(fm, "ensure_tab", get_tab)
    monkeypatch.setattr(fm, "read", fetch)
    monkeypatch.setattr(fm, "api", put)
    n = 2 if lost_reply == "buy" else 6
    for i in range(1, n + 1):
        day = dates[i]
        if i == disrupted:
            lost["限价晨核2026"] = True
            with pytest.raises(src.InputError, match="TimeoutError"):
                invoke("morning", day, publish=report.publish)
            assert not archive.dispatch_path(live, day).exists()
            assert not lost
        if i != disrupted or lost_reply == "timely_retry":
            receipt = invoke("morning", day, publish=report.publish)
            assert invoke("morning", day, publish=report.publish) == receipt
        end = invoke("plan", day, publish=report.publish)
        assert invoke("plan", day, publish=report.publish) == end
    assert len(sends) == n * 4 and len(tabs) == 4
    for name, tab in tabs.items():
        if name == "限价漏斗2026":
            assert len(tab) == 11
            assert {row[0] for row in tab[1:]} == {dates[n]}
        else:
            assert len(tab) == n + 1

    def state():
        return {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}

    original = state()
    monkeypatch.setattr(fm, "tenant_token", lambda: pytest.fail("核账不应触达飞书"))
    verified = service.audit(live=live, cache=cache)
    assert state() == original
    perf = verified["performance"]
    totals = perf["total"]
    assert perf["scope"] == "sealed_model_only" and perf["annual"] == {"2026": totals}
    assert totals["begin"] == dates[0] and totals["end"] == dates[n]
    assert totals["trading_days"] == n + 1
    assert totals["cumulative_return"] == pytest.approx(verified["model_nav"] - 1)
    assert totals["max_drawdown"] == pytest.approx(end["account"]["max_drawdown"])
    assert totals["win_rate"] == (None if lost_reply in ("buy", "sell") else 0.0)
    assert totals["model_buys"] == int(lost_reply != "buy")
    assert totals["canceled"] == int(lost_reply == "buy")
    assert totals["unfilled"] == 0 and perf["unfilled_dates"] == []
    expected_delays = (
        [] if lost_reply == "buy" else dates[3 : 7 if lost_reply == "sell" else 6]
    )
    assert perf["deferred_sale_dates"] == expected_delays
    assert totals["deferred_sales"] == len(expected_delays)
    assert perf["missing_required_mornings"] == []
    assert verified["pending_morning"] is None
    assert verified["replayed"] == verified["verified_plans"] == n + 1
    assert verified["verified_mornings"] == n + 1
    assert verified["model_nav"] == end["account"]["nav"]
    missing = lost_reply in ("buy", "sell")
    assert verified["confirmed_dispatches"] == n - 1 - int(missing)
    assert verified["missing_dispatches"] == ([dates[disrupted]] if missing else [])
    assert verified["held"] == ([CODE] if lost_reply == "sell" else [])
    assert verified["closed"] == int(not missing) and verified["won"] == 0
    if lost_reply == "buy":
        assert verified["model_nav"] == 1.0 and end["events"][0]["kind"] == "取消"
    elif lost_reply == "sell":
        assert verified["model_nav"] == pytest.approx(0.5 + 0.5 * 6.48 / 9.99)
        assert end["has_sell"] and end["events"][0]["kind"] == "延卖"
    else:
        assert verified["model_nav"] == pytest.approx(0.5 + 0.5 * 6.24 / 9.99)
        assert not end["has_sell"] and end["events"][0]["kind"] == "模型卖出"


def test_closing_quote_history_is_pinned_to_the_previous_commit(tmp_path, monkeypatch):
    monkeypatch.setattr(cfg, "HISTORY_DAYS", 3)
    dates = ["20261216", "20261217", "20261218", "20261221"]
    prior = dict(date=dates[2], next_day=dates[3])
    cal = dict(day=dates[3], previous=dates[2], sessions=dates)
    manifest = tmp_path / "snapshot" / dates[2] / "manifest.json"
    previous_hashes = {d: str(i) * 64 for i, d in enumerate(dates[:-1])}
    source = dict(day=dates[2], profile=cfg.RULE_PROFILE, quotes=previous_hashes)
    with pytest.raises(src.InputError, match="清单缺失"):
        snapshot.previous_quotes(tmp_path, cal, prior)
    src.store(manifest, source)
    prior["input_sha256"] = src.digest(manifest)
    pins = snapshot.previous_quotes(tmp_path, cal, prior)
    assert pins == {k: previous_hashes[k] for k in dates[1:-1]}
    seen = []
    boundary = object()

    def load(pro, day, cache, *, fresh=False, expected=None):
        seen.append((day, pro, fresh, expected))
        assert cache == tmp_path
        return day

    monkeypatch.setattr(src, "quote", load)
    result = src.history(boundary, cal, tmp_path, pinned=pins)
    assert list(result) == dates[1:]
    assert seen == [
        (dates[1], None, False, pins[dates[1]]),
        (dates[2], None, False, pins[dates[2]]),
        (dates[3], boundary, True, None),
    ]
    wrong = {**cal, "sessions": ["20261214", dates[0], *dates[2:]]}
    with pytest.raises(src.InputError, match="窗口不连续"):
        snapshot.previous_quotes(tmp_path, wrong, prior)
    src.store(manifest, {**source, "quotes": {**previous_hashes, dates[2]: "e" * 64}})
    with pytest.raises(src.InputError, match="封存摘要"):
        snapshot.previous_quotes(tmp_path, cal, prior)


@pytest.mark.parametrize(
    "change", ["table", "index", "both", "date", "count", "lost_table", "lost_index"]
)
def test_history_corruption_never_refetches_or_overwrites_original(
    tmp_path, monkeypatch, change
):
    day = cfg.PREVIOUS_DAY
    path = tmp_path / "quotes" / (day + ".parquet")
    index = path.with_suffix(".json")
    frame = pd.DataFrame(dict(day=[day] * 4500, close=range(1, 4501)))
    src.atomic(path, frame.to_parquet(index=True))
    expected = src.digest(path)
    meta = dict(day=day, rows=len(frame), sha256=expected)
    src.store(index, meta)
    monkeypatch.setattr(
        src, "day_frame", lambda *a: pytest.fail("不应重新拉取封存行情")
    )
    pd.testing.assert_frame_equal(
        src.quote(None, day, tmp_path, expected=expected), frame
    )
    if change in {"table", "both"}:
        src.atomic(path, frame.assign(close=1234.0).to_parquet(index=True))
    if change == "both":
        src.store(index, {**meta, "sha256": src.digest(path)})
    if change == "date":
        src.store(index, {**meta, "day": "20261215"})
    if change == "count":
        src.store(index, {**meta, "rows": len(frame) + 1})
    if change == "index":
        src.store(index, {**meta, "sha256": "f" * 64})
    if change == "lost_table":
        path.unlink()
    if change == "lost_index":
        index.unlink()
    before = {file.name: src.digest(file) for file in path.parent.iterdir()}
    with pytest.raises(src.InputError, match="报价"):
        src.quote(object(), day, tmp_path, expected=expected)
    assert before == {file.name: src.digest(file) for file in path.parent.iterdir()}


def test_bridge_market_inputs_are_separate_from_the_original_v1_plan(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(cfg, "HISTORY_DAYS", 3)
    days = ["20261214", "20261215", cfg.ORIGIN, cfg.PREVIOUS_DAY]
    cal = dict(day=days[-1], previous=days[-2], sessions=days)
    last = dict(date=days[-2], next_day=days[-1], sha256=cfg.ORIGIN_SHA)
    path = tmp_path / "snapshot" / days[-2] / "manifest.json"
    source = dict(day=days[-2], quotes={d: d * 8 for d in days[:-1]})
    src.store(path, source)
    with pytest.raises(src.InputError, match="封存摘要"):
        snapshot.previous_quotes(tmp_path, cal, last)
    monkeypatch.setattr(cfg, "ORIGIN_INPUT_SHA", src.digest(path))
    assert list(snapshot.previous_quotes(tmp_path, cal, last)) == days[1:-1]
    with pytest.raises(src.InputError, match="交接计划"):
        snapshot.previous_quotes(tmp_path, cal, {**last, "sha256": "0" * 64})


def test_unfinished_morning_and_absent_morning_are_distinct(tmp_path, monkeypatch):
    dates, invoke, live = history(tmp_path, monkeypatch)
    cache = tmp_path / "cache"

    def reopen(folder, day):
        cal = src.calendar(None, day)
        return cal, snapshot.collect(None, cal, folder)

    monkeypatch.setattr(snapshot, "reopen", reopen)
    invoke("plan", dates[1])
    result = invoke("plan", dates[2])
    assert result["events"][0]["kind"] == "取消"
    first = service.audit(live=live, cache=cache)
    assert first["performance"]["missing_required_mornings"] == [dates[2]]
    assert not first["pending_morning"] and not first["missing_dispatches"]
    invoke("morning", dates[3])
    last = service.audit(live=live, cache=cache)
    assert last["pending_morning"] == dates[3]
    assert last["performance"] == first["performance"]
    assert last["performance"]["total"]["closed"] == 0
    assert last["performance"]["total"]["win_rate"] is None
    assert last["performance"]["total"]["max_drawdown"] == 0


def test_calendar_year_summary_marks_open_floating_returns_and_resets_only_the_peak():
    from online.a21337 import scorecard

    dates = ["20261230", "20261231", "20270104", "20270105", "20270106"]
    nav = [1.0, 1.03, 1.01, 0.99, 1.00, 1.04]
    rows = [
        dict(
            date=day,
            before=nav[i],
            nav=nav[i + 1],
            closed=int(i == 4),
            won=int(i == 4),
            held=i < 4,
            kind="模型买入" if i == 0 else "模型卖出" if i == 4 else "持有",
            missing=False,
            review=False,
        )
        for i, day in enumerate(dates)
    ]
    total = scorecard.summarize(rows)
    assert total["cumulative_return"] == pytest.approx(0.04)
    assert total["max_drawdown"] == pytest.approx(1 - 0.99 / 1.03)
    assert total["peak"] == dates[0] and total["trough"] == dates[2]
    assert total["recovery"] == dates[4]
    year1 = scorecard.summarize(rows[:2])
    year2 = scorecard.summarize(rows[2:])
    assert year1["win_rate"] is None and year1["recovery"] is None
    assert year1["cumulative_return"] == pytest.approx(0.01)
    assert year2["initial_nav"] == 1.01 and year2["peak"] == "initial"
    assert year2["max_drawdown"] == pytest.approx(1 - 0.99 / 1.01)
    assert year2["closed"] == 1 and year2["win_rate"] == 1.0
    assert (1 + year1["cumulative_return"]) * (
        1 + year2["cumulative_return"]
    ) == pytest.approx(1.04)


def test_duplicate_credit_and_unconfirmed_purchase_fail_account_audit(
    tmp_path, monkeypatch
):
    from online.a21337 import scorecard

    dates, invoke, _ = history(tmp_path, monkeypatch)
    initial = invoke("plan", dates[1])
    invoke("morning", dates[2])
    purchase = invoke("plan", dates[2])
    assert scorecard.movement(initial, purchase)["kind"] == "模型买入"
    with pytest.raises(src.InputError, match="回读"):
        scorecard.movement(initial, {**purchase, "dispatch_sha256": None})
    altered = copy.deepcopy(purchase)
    altered["events"][0]["used"] += 0.001
    with pytest.raises(src.InputError, match="资金"):
        scorecard.movement(initial, altered)
    with pytest.raises(src.InputError, match="数量"):
        scorecard.movement(initial, {**purchase, "events": purchase["events"] * 2})


@pytest.mark.parametrize("step", ["write", "rename"])
@pytest.mark.parametrize("direction", ["buy", "sell"])
def test_dispatch_storage_cutoff_fails_closed(tmp_path, monkeypatch, direction, step):
    """飞书按时返回，落本地凭据时才越线。不能让晚间误用一份迟到凭据。"""
    dates, invoke, live = history(tmp_path, monkeypatch)
    index = 2 if direction == "buy" else 6
    for d in dates[1:index]:
        invoke("morning", d)
        invoke("plan", d)
    day = dates[index]
    current = datetime.strptime(day + "092259", "%Y%m%d%H%M%S").replace(
        tzinfo=src.SH, microsecond=999999
    )
    target = archive.dispatch_path(live, day)
    original = archive.store
    rename = type(target).replace

    def slow_store(path, payload):
        nonlocal current
        original(path, payload)
        if step == "write" and payload.get("kind") == "dispatch":
            current = current.replace(minute=23, second=0, microsecond=0)

    def slow_rename(path, destination):
        nonlocal current
        result = rename(path, destination)
        if step == "rename" and destination == target:
            current = current.replace(minute=23, second=0, microsecond=0)
        return result

    with monkeypatch.context() as patch:
        patch.setattr(archive, "store", slow_store)
        patch.setattr(type(target), "replace", slow_rename)
        with pytest.raises(src.InputError, match="截止"):
            invoke("morning", day, clock=lambda: current)
    assert not target.exists()
    assert target.with_suffix(".pending").is_file()
    receipt = archive.read(live, "morning", day)
    assert archive.executable(receipt) and archive.dispatch(live, day, receipt) is None
    plan = invoke("plan", day)
    assert plan["dispatch_sha256"] is None
    assert plan["events"][0]["kind"] == ("取消" if direction == "buy" else "延卖")
    assert bool(plan["account"]["positions"]) == (direction == "sell")
    assert archive.inspect_chain(live)["last_plan"] == day


def test_delayed_duplicate_cannot_unconfirm_a_timely_dispatch(tmp_path, monkeypatch):
    dates, invoke, live = history(tmp_path, monkeypatch)
    invoke("plan", dates[1])
    day = dates[2]
    current = datetime(2026, 12, 21, 9, 21, tzinfo=src.SH)
    received = invoke("morning", day, clock=lambda: current)
    target = archive.dispatch_path(live, day)
    stamped = target.read_bytes()
    original = archive.dispatch
    in_retry = False

    def delayed_read(*args):
        nonlocal current
        result = original(*args)
        if in_retry:
            current = current.replace(minute=23)
        return result

    def delivery(data):
        nonlocal in_retry
        assert data == received
        in_retry = True

    with monkeypatch.context() as patch:
        patch.setattr(archive, "dispatch", delayed_read)
        with pytest.raises(src.InputError, match="截止"):
            invoke("morning", day, clock=lambda: current, publish=delivery)
    assert target.read_bytes() == stamped
    assert not target.with_suffix(".pending").exists()
    plan = invoke("plan", day)
    assert plan["dispatch_sha256"] == json.loads(stamped)["sha256"]
    assert plan["events"][0]["kind"] == "模型买入"
