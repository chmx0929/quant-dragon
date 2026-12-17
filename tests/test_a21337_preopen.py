"""盘前不读取当日成交，不给缺失清单或重复回复开绿灯。"""

from datetime import datetime, timedelta

import pandas as pd
import pytest

from online.a21337 import preopen as market, provider as src


def frame():
    codes = ["000001.SZ", "600001.SH"]
    master = pd.DataFrame(
        dict(
            name=["正常股", "*ST构造"], list_date=["20000101"] * 2, delist_date=["", ""]
        ),
        index=codes,
    )
    st = pd.DataFrame(index=[])
    limits = pd.DataFrame(
        dict(pre_close=[11.0, 10.0], up_limit=[12.1, 11.0], down_limit=[9.9, 9.0]),
        index=codes,
    )
    halt = pd.DataFrame(columns=["suspend_timing"])
    return master, st, limits, halt


def test_day_reference_and_cancellations_without_reordering():
    args = frame()

    def check(code="000001.SZ", blocked=None):
        return market.order_check(
            dict(code=code, name="示例", cap_bp=-100, budget=0.2),
            "20261218",
            *args,
            blocked or {},
        )

    row = check()
    assert row["approved"] and row["limit_fen"] == 1088 and row["reference_fen"] == 1100
    assert not check("600001.SH")["approved"]
    assert not check(blocked={"000001.SZ": ["立案"]})["approved"]
    args[2].at["000001.SZ", "pre_close"] = float("nan")
    assert not check()["approved"]
    args[3].loc["000001.SZ"] = ["09:30-15:00"]
    assert not check()["approved"]


def test_expired_or_mismatched_list_is_not_empty_success(monkeypatch):
    monkeypatch.setattr(
        src, "query", lambda *_a, **_k: pd.DataFrame(columns=["ts_code", "trade_date"])
    )
    with pytest.raises(market.AwaitingMarketData):
        market.refreshed(None, "20261218", "stock_st", "ts_code,trade_date")
    old = pd.DataFrame([dict(ts_code="600001.SH", trade_date="20261217")])
    monkeypatch.setattr(src, "query", lambda *_a, **_k: old)
    with pytest.raises(src.InputError, match="日期"):
        market.refreshed(None, "20261218", "stock_st", "ts_code,trade_date")


def test_wait_is_bounded_and_only_for_pending_data():
    t = [datetime(2026, 12, 18, 9, 0, tzinfo=src.SH)]
    calls = []

    def advance(seconds):
        t[0] += timedelta(seconds=seconds)

    def check():
        calls.append(t[0])
        if t[0].minute < 20:
            raise market.AwaitingMarketData("尚未发布")
        return "ok"

    assert market.wait_for_publication(check, clock=lambda: t[0], pause=advance) == "ok"
    assert t[0].minute == 20 and len(calls) <= 4

    def pending():
        raise market.AwaitingMarketData("仍未发布")

    with pytest.raises(src.InputError, match="取消新买"):
        market.wait_for_publication(pending, clock=lambda: t[0], pause=advance)
    assert t[0].strftime("%H%M%S") == "092145"

    def fatal():
        raise src.InputError("校验不通过")

    with pytest.raises(src.InputError, match="校验不通过"):
        market.wait_for_publication(fatal, clock=lambda: t[0], pause=advance)


def test_no_network_on_empty_bridge():
    from config import a21337 as cfg

    last = dict(
        date="20261216",
        next_day="20261217",
        code="",
        has_buy=False,
        has_sell=False,
        sha256=cfg.ORIGIN_SHA,
    )
    result = market.review(None, dict(day="20261217", previous="20261216"), last, None)
    assert not result["approved"] and not result["exits"]
    assert result["decision"] == "无候选，空仓"
