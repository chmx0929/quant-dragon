import pickle
import sys
from datetime import datetime

import numpy as np
import pandas as pd
import pytest

from research.rebuild import v7_sector_panel as sector


def test_pit_switches_on_effective_date_and_static_uses_end_date(tmp_path, monkeypatch):
    snapshot = tmp_path / "panel.pkl"
    dates = ["20220104", "20220105", "20220106"]
    snapshot.write_bytes(pickle.dumps({
        "start": dates[0], "end": dates[-1], "fetched_at": dates[-1],
        "sw_quotes": {"旧行业": {}, "新行业": {}},
        "membership": [
            ("600000.SH", "旧行业", "旧二级A", dates[0], dates[1]),
            ("600000.SH", "新行业", "新二级B", dates[1], ""),
            ("600001.SH", "旧行业", "旧二级A", dates[0], ""),
            ("600001.SH", "新行业", "新二级B", dates[1], ""),
        ],
    }))
    monkeypatch.setattr(sector, "SNAPSHOT", snapshot)
    args = (dates, ["600000.SH", "600001.SH"], {}, {}, np.ones((3, 2)), [True, True])
    dated = sector.SectorPanel("sw1-pit", *args)
    static = sector.SectorPanel("sw1-static", *args)
    assert list(dated.members("旧行业", 0)) == ["600000.SH", "600001.SH"]
    assert list(dated.members("旧行业", 1)) == []
    assert list(dated.members("新行业", 1)) == ["600000.SH"]
    assert list(static.members("新行业", 0)) == ["600000.SH"]
    assert dated.coverage["ambiguous_stock_days"] == 2


def test_theme_falls_back_to_parent_until_etf_warmup(tmp_path, monkeypatch):
    snapshot = tmp_path / "panel.pkl"
    days = [f"{i:08d}" for i in range(1, 60)]
    codes = [f"60000{i}.SH" for i in range(6)]
    snapshot.write_bytes(pickle.dumps({
        "start": days[0], "end": days[-1], "fetched_at": days[-1],
        "themes": {"新题材": {"members": codes[:5], "etf": "512345.SH"}},
        "funds": {"512345.SH": {"dates": days[2:]}},
    }))
    monkeypatch.setattr(sector, "SNAPSHOT", snapshot)
    panel = sector.SectorPanel("theme-etf", days, codes, dict.fromkeys(codes, "母行业"),
                               {}, np.ones((len(days), len(codes))), [True] * len(codes))
    assert list(panel.members("母行业", 56)) == codes
    assert list(panel.members("母行业", 57)) == codes[5:]
    assert list(panel.members("母行业 / 新题材", 57)) == codes[:5]


def test_pit_etf_uses_same_dated_constituent_and_native_price_history(tmp_path, monkeypatch):
    days = [f"{i:08d}" for i in range(1, 61)]
    sector_name, fund = next(iter(sector.SW2_FUNDS.items()))
    stock = "600000.SH"
    snapshot = tmp_path / "panel.pkl"
    snapshot.write_bytes(pickle.dumps({
        "start": days[0], "end": days[-1], "fetched_at": days[-1],
        "membership": [(stock, "电子", sector_name, days[0], days[58])],
        "sw_quotes": {sector_name: {"code": "SW"}}, "funds": {fund: {"dates": days}},
    }))
    monkeypatch.setattr(sector, "SNAPSHOT", snapshot)
    panel = sector.SectorPanel("sw2-etf-pit", days, [stock], {}, {}, np.ones((60, 1)), [True])
    label = "ETF·" + sector_name
    assert list(panel.members(sector_name, 54)) == [stock]
    assert list(panel.members(label, 55)) == [stock]
    assert list(panel.members(sector_name, 55)) == []
    assert list(panel.members(label, 58)) == []


def test_refresh_replaces_older_publication_and_prices_the_full_study(tmp_path, monkeypatch):
    from datahub import rate_limit
    from scripts import compare_v7_sectors as compare

    days = ["20261203", "20261204"]
    fund = "515880.SH"
    class Market:
        def index_classify(self, **kw):
            return pd.DataFrame({"industry_name": [f"行业{i}" for i in range(31)], "index_code": list(range(31))})

        def index_member_all(self, **kw):
            return pd.DataFrame([dict(ts_code="600000.SH", l2_name="二级", l2_code="L2", in_date=days[0], out_date="")])

        def sw_daily(self, **kw):
            return pd.DataFrame(dict(trade_date=days, close=[100, 100], pct_change=[0, 0], amount=[1, 2]))

        def fund_daily(self, **kw):
            return pd.DataFrame(dict(trade_date=days, open=[100, 50], high=[100, 50], low=[100, 50],
                                     close=[100, 50], pct_chg=[0, 0], amount=[11, 13]))

        def fund_adj(self, **kw):
            return pd.DataFrame(dict(trade_date=days, adj_factor=[1, 2]))

    etfs = tmp_path / "data/etf"
    etfs.mkdir(parents=True)
    (etfs / "theme_data.pkl").write_bytes(pickle.dumps({"通信": dict(members=[], etf=fund, etf_name="主题基金")}))
    (etfs / "industry_etf.pkl").write_bytes(pickle.dumps({"通信设备": dict(code=fund, name="行业基金")}))
    raw_path, published = tmp_path / "raw.pkl", tmp_path / "published.pkl"
    published.write_bytes(pickle.dumps({"end": days[0]}))
    monkeypatch.setattr(compare, "ROOT", tmp_path)
    monkeypatch.setattr(compare, "DEFAULT_SNAPSHOT", raw_path)
    monkeypatch.setattr(compare, "PUBLISHED_SNAPSHOT", published)
    monkeypatch.setattr(rate_limit, "get_pro", Market)
    compare.fetch(days[0], days[-1])
    raw, fresh = (pickle.loads(path.read_bytes()) for path in (raw_path, published))
    assert raw["funds"][fund]["close"] == [100, 50]
    assert fresh["end"] == days[-1] and datetime.fromisoformat(fresh["fetched_at"]).tzinfo is not None
    assert set(sector.SW2_FUNDS.values()) <= fresh["funds"].keys()
    priced = fresh["funds"][fund]
    assert all(priced[col] == [50, 50] for col in ("open", "high", "low", "close"))
    assert priced["pct"] == [0, 0] and priced["amount"] == [11, 13]
    frozen = pickle.loads(compare.industry_from_published().read_bytes())
    assert frozen["通信设备"]["close"] == priced["close"] and frozen["通信设备"]["name"] == "行业基金"


def test_run_rejects_stale_sector_cache_before_first_trade(tmp_path, monkeypatch, capsys):
    from scripts import compare_v7_sectors as compare

    market, panel = tmp_path / "market.pkl", tmp_path / "panel.pkl"
    market.write_bytes(pickle.dumps({"20261203": {}, "20261204": {}}))
    panel.write_bytes(pickle.dumps({"end": "20261203"}))
    monkeypatch.setattr(compare, "SNAPSHOT", panel)
    monkeypatch.setattr(compare, "PUBLISHED_SNAPSHOT", panel)
    monkeypatch.setattr(sys, "argv", ["compare_v7_sectors.py", "run", "--cache", str(market)])
    with pytest.raises(SystemExit):
        compare.main()
    assert "20261204" in capsys.readouterr().err


def test_archived_parameters_require_matching_study_date_and_snapshot(tmp_path, monkeypatch):
    import hashlib
    import json
    from scripts import compare_v7_sectors as compare

    params = {"vol_b": 1.2, "min_limit_up": 40, "exit_sec_drop": -2.5}
    archived = tmp_path / "etf.json"
    archived.write_text(json.dumps({"meta": {"params": params}}), encoding="utf8")
    monkeypatch.setattr(compare, "FROZEN_BASE", archived)
    monkeypatch.setattr(compare, "FROZEN_BASE_SHA", hashlib.sha256(archived.read_bytes()).hexdigest())
    for snapshot in compare.FROZEN_SECTORS:
        assert compare.baseline_params("auto", "20261204", snapshot) == params
        assert compare.baseline_params("auto", "20261207", snapshot) is None
        assert compare.baseline_params("current", "20261204", snapshot) is None
    assert compare.baseline_params("auto", "20261204", "new-snapshot") is None
    assert compare.baseline_params("frozen-20261204", "20261207", "new-snapshot") == params
    archived.write_text("{}", encoding="utf8")
    with pytest.raises(ValueError, match="指纹"):
        compare.baseline_params("frozen-20261204", "20261204", "new-snapshot")
