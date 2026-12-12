"""归档重推不得绕过新判定的账户停机。"""

import json
from types import SimpleNamespace

import pytest

from config import v7
from engine.v7_ledger import replay_fills
from scripts import feishu_nav_sync, feishu_funnel_sync, funnel_v7, quant_v7


def test_kill_takes_precedence_over_a_legacy_buy_snapshot():
    rec = {
        "date": "20261211",
        "params": v7.as_backtest_args(),
        "candidates": [
            dict(
                code="600001.SH",
                type="B",
                pct=7,
                amt_yi=2,
                gain_since_low=0.1,
                sector="测试",
            )
        ],
    }
    saved = {"entry_plan": {"mode": "buy", "buy_code": "600001.SH"}}
    body, meta = quant_v7.build_push(
        rec,
        saved,
        rec["date"],
        exit_res={"status": "empty"},
        kill={"level": "L1", "block_new": True},
    )
    assert meta["entry_plan"]["mode"] == "kill_switch"
    assert meta["entry_plan"]["buy_code"] is None
    assert meta["n_recommend"] == 0 and not meta["codes"]
    assert "不执行买入" in body and "今日无新增候选" not in body
    assert saved["entry_plan"]["mode"] == "buy"


def test_out_of_order_fill_registration_separates_closed_and_new_cycles():
    rows = [
        dict(date="20261210", code="600001.SH", side="buy", shares=100, price=10),
        dict(
            date="20261211",
            code="600001.SH",
            side="buy",
            shares=100,
            price=9,
            ts="2026-12-11T21:00:00",
            filled_at="2026-12-11T01:31:00Z",
        ),
        dict(
            date="20261211",
            code="600001.SH",
            side="sell",
            shares=100,
            price=9.1,
            ts="2026-12-11T21:01:00",
            filled_at="2026-12-11T09:30:00+08:00",
        ),
    ]
    positions, closed, errors = replay_fills(rows)
    assert not errors and len(closed) == 1 and closed[0]["exit"] == 9.1
    assert len(positions) == 1 and positions[0]["entry"] == 9


def test_funnel_refuses_old_file_if_picker_failed(tmp_path, monkeypatch):
    reports = tmp_path / "reports"
    reports.mkdir()
    (reports / "funnel_raw.json").write_text('{"date": "20261210"}')
    (reports / "pick_v7.json").write_text('{"date": "20261211"}')
    monkeypatch.setattr(funnel_v7, "ROOT", tmp_path)
    monkeypatch.setattr(
        funnel_v7.subprocess,
        "run",
        lambda *a, **kw: SimpleNamespace(returncode=4, stderr="缺行业"),
    )
    with pytest.raises(RuntimeError, match="缺行业"):
        funnel_v7.read_source()


def test_funnel_uses_same_day_archive_and_rejects_changed_pick(tmp_path, monkeypatch):
    reports = tmp_path / "reports"
    reports.mkdir()
    source = dict(
        date="20261211", check={"ok": True}, survivors=[{"code": "600001.SH"}]
    )
    (reports / "v7_funnel_20261211.json").write_text(json.dumps(source))
    pick = reports / "pick_v7.json"
    pick.write_text(
        json.dumps(dict(date="20261211", all_candidates=source["survivors"]))
    )
    monkeypatch.setattr(funnel_v7, "ROOT", tmp_path)
    assert funnel_v7.read_source() == source
    pick.write_text(json.dumps(dict(date="20261211", all_candidates=[])))
    with pytest.raises(ValueError, match="名单不符"):
        funnel_v7.read_source()
    (reports / "funnel_v7.json").write_text(json.dumps(source))
    monkeypatch.setattr(feishu_funnel_sync, "ROOT", tmp_path)
    monkeypatch.setattr(
        feishu_funnel_sync, "tenant_token", lambda: pytest.fail("不应访问飞书")
    )
    assert feishu_funnel_sync.main() == 2


def test_nav_block_requires_same_day_and_marks_empty_ledger(tmp_path, monkeypatch):
    reports = tmp_path / "reports"
    reports.mkdir()
    monkeypatch.setattr(feishu_nav_sync, "live_realized", lambda: (0, 0))
    base = dict(meta=dict(end="20261204"), net_cum=1.0)
    (reports / "v7_base_latest.json").write_text(json.dumps(base))
    nav = dict(end="20261203", net_cum_pct=1.0, mdd_net_nav_pct=2.0)
    path = reports / "v7_nav.json"
    path.write_text(json.dumps(nav))
    with pytest.raises(ValueError, match="截止日期"):
        feishu_nav_sync.nav_rows_from_local(tmp_path)
    nav["end"] = "20261204"
    path.write_text(json.dumps(nav))
    rows = feishu_nav_sync.nav_rows_from_local(tmp_path)
    assert "尚无" in rows[-2][1] and "事后成分" in rows[-1][0]
