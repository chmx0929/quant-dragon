from math import sqrt

import pytest

from config import v7
from scripts import v7_shadow_account as account


def signal(day, prev, candidate=None):
    return dict(date=day, prior_close_date=prev, params=v7.as_backtest_args(),
                groups={group: dict(candidate=candidate if group == "train_net" else None)
                        for group in account.GROUPS})


def test_paper_account_preserves_orders_cash_and_adjustment_basis(tmp_path, monkeypatch):
    days = ["20261207", "20261208", "20261209", "20261210", "20261211"]
    code = "600001.SH"
    candidate = dict(code=code, sector="行业", abort_open_above=11.0)
    market = {d: {code: dict(open=10., close=10.)} for d in days}
    cache = tmp_path / "market.pkl"

    def fills(current, path, end):
        def fill(code, day, side):
            if side == "sell" and day == days[2]:
                return None, None, "跌停"
            return current[day][code]["open"], 10.0, None
        return fill

    def judge(day, positions, cache, **kwargs):
        return dict(market=dict(ok=True),
                    positions=[dict(action="sell", exit_rules=["stock_break"]) for _ in positions])

    monkeypatch.setattr(account, "_fill_reader", fills)
    monkeypatch.setattr(account, "judge", judge)
    def advance(i, order=candidate):
        return account.advance(days[i], market, cache, signal(days[i], days[i-1], order), directory=tmp_path)

    first = advance(0)
    assert first["groups"]["train_net"]["position"] is None
    bought = advance(1)["groups"]["train_net"]
    assert bought["position"]["exit_signal_date"] == days[1]
    assert bought["nav"] == pytest.approx(sqrt(1 - first["cost_roundtrip_pct"] / 100))
    # 新一份日快照的前复权锚发生变化。同一笔买入的原始现金成本保持不变。
    for row in market.values():
        row[code].update(open=5., close=5.)
    pending = advance(2)["groups"]["train_net"]
    assert pending["position"]["exit_signal_date"] == days[1]
    assert pending["nav"] == bought["nav"]
    assert [e["action"] for e in pending["events"]] == ["sell_pending", "buy_cancel"]
    market[days[3]][code].update(open=5.5, close=5.6)
    sold = advance(3)["groups"]["train_net"]
    assert sold["nav"] == pytest.approx(1.1 * (1 - first["cost_roundtrip_pct"] / 100))
    assert [e["action"] for e in sold["events"]] == ["sell", "buy_cancel"]
    assert sold["net_win_pct"] == 100 and sold["position"] is None
    assert advance(1)["groups"]["train_net"] == bought
    again = advance(4, None)
    assert again["groups"]["stock_bull_7_28_56"]["cash"] == account.INITIAL
    assert again["groups"]["train_net"]["position"]["entry_date"] == days[4]


def test_missing_close_must_be_recovered_from_archived_signal(tmp_path):
    import json
    days = ["20261207", "20261208", "20261209"]
    market = dict.fromkeys(days, {})
    def advance(i):
        return account.advance(days[i], market, tmp_path / "market.pkl",
                               signal(days[i], days[i-1]), directory=tmp_path)
    advance(0)
    with pytest.raises(FileNotFoundError, match=days[1]):
        advance(2)
    assert not (tmp_path / "accounts" / (days[2] + ".json")).exists()
    (tmp_path / "signals").mkdir()
    (tmp_path / "signals" / (days[1] + ".json")).write_text(json.dumps(signal(days[1], days[0])))
    assert advance(2)["started"] == days[0]
    assert advance(1)["date"] == days[1]


def test_buy_at_gap_threshold_expires_without_cost(tmp_path, monkeypatch):
    days = ["20261207", "20261208"]
    market = dict.fromkeys(days, {})
    monkeypatch.setattr(account, "_fill_reader", lambda *args: lambda *args: (11., 11., None))
    order = dict(code="600001.SH", sector="银行", abort_open_above=11.)
    account.advance(days[0], market, tmp_path, signal(days[0], "", order), directory=tmp_path)
    group = account.advance(days[1], market, tmp_path, signal(days[1], days[0]),
                            directory=tmp_path)["groups"]["train_net"]
    assert group["position"] is None and group["cash"] == account.INITIAL
    assert group["events"][0]["reason"] == "达到高开放弃价"
