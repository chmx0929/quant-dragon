import hashlib
import json
import pickle
from datetime import datetime

import numpy as np
import pandas as pd
import pytest

from datahub import v7_pit
from engine import v7_members
from research.rebuild.v7_fine_panel import FinePanel


class HistoryAPI:
    def __init__(self, rows):
        self.rows = rows

    def bak_basic(self, **params):
        assert params["fields"] == "trade_date,ts_code,industry"
        return pd.DataFrame(self.rows, columns=["trade_date", "ts_code", "industry"])


def test_vendor_effective_date_is_distinct_from_capture_time_and_retries_are_immutable(tmp_path):
    day = "20220104"
    api = HistoryAPI([(day, "600001.SH", "汽车"), (day, "600002.SH", None)])
    path = v7_pit.fetch_fine(api, day, tmp_path)
    original = path.read_bytes()
    assert v7_pit.fetch_fine(HistoryAPI([]), day, tmp_path).read_bytes() == original
    records, provenance = v7_pit.query_fine(day, tmp_path)
    assert records == {"600001.SH": "汽车"}
    assert provenance["source"] == "Tushare.bak_basic" and provenance["rows"] == 2
    assert provenance["effective"] == day and datetime.fromisoformat(provenance["observed_at"]).tzinfo
    assert v7_pit.query_fine("20220103", tmp_path)[0] is None
    with pytest.raises(ValueError, match="Invalid or duplicate"):
        v7_pit.fetch_fine(api, "20220105", tmp_path)
    with pytest.raises(ValueError, match="Invalid or duplicate"):
        v7_pit.fetch_fine(HistoryAPI([("20220106", "X", "A")]*2), "20220106", tmp_path)
    with pytest.raises(ValueError, match="No bak_basic"):
        v7_pit.fetch_fine(HistoryAPI([]), "20220107", tmp_path)


def test_concepts_use_observation_timestamp_exact_index_code_and_true_vendor_origin(tmp_path):
    archive = tmp_path / "v7"
    catalog = {"name": {"code": "X.TI"}, "other": {"code": "Y.TI"}}
    v7_pit.freeze(tmp_path / "ths_20220103.json", {
        "generated_at": "2022-01-04T18:00:00Z",
        "themes": {"renamed": {"code": "X.TI", "members": ["A"]},
                   "other": {"code": "Z.TI", "members": ["Z_stock"]}}})
    v7_pit.freeze(archive / "20220106.json", {
        "observed_at": "2022-01-06T15:10:00+08:00",
        "concept_codes": {"one": "X.TI", "two": "Y.TI"},
        "sources": {"one": "archive:20220103", "two": "static_members"},
        "members": {"one": ["old_or_wrong"], "two": ["future"]}})
    v7_pit.freeze(archive / "20220107.json", {
        "observed_at": "2022-01-07T16:00:00+08:00",
        "concept_codes": {"one": "Y.TI"}, "sources": {"one":"ths_member"},
        "members":{"one":[{"code":"B"}, {"code":"B"}]}})
    evidence = v7_members.observed_updates(catalog, archive)
    assert v7_members.as_of("20220104", sorted(evidence)) is None
    assert evidence["20220105"] == evidence["20220106"] == {"name":["A"]}
    assert evidence["20220107"] == {"name":["A"], "other":["B"]}


def test_daily_members_and_quotes_change_only_on_effective_date(tmp_path):
    days = ["20220104", "20220105", "20220106", "20220107"]
    codes = ["A", "B"]
    fine, proxies = tmp_path / "fine", tmp_path / "proxies"
    for d, assignments in [(days[0], {"A":"甲", "B":"乙"}), (days[1], {"A":"乙", "B":"乙"}),
                           (days[3], {"A":"乙", "B":"乙"})]:
        v7_pit.freeze(fine / (d+".json.gz"), dict(effective=d, assignments=assignments))
    v7_pit.freeze(proxies / (days[1]+".json"), dict(effective=days[1], observed_at="2022-01-05T16:02:00+08:00",
                                                 mapping={"乙":"F"}))
    fund = dict(code="F", dates=days, close=[1,2,3,4], pct=[0,1,1,1], amount=[20]*4)
    args = (days, codes, {"乙":fund}, np.ones((4,2)), np.array([[4,2]]*4), np.ones((4,2)),
            [True,False],fine,proxies)
    dated, static = FinePanel("fine-pit", *args), FinePanel("fine-static", *args)
    assert dated.sector_at(0, 0) == "甲" and dated.sector_at(0, 1) == "乙"
    assert dated.quotes["乙"]["pct"][0] == 2 and dated.quotes["乙"]["pct"][1] == 3
    assert dated.members("乙 [ETF F]",1).tolist() == codes and dated.members("乙",1).tolist() == []
    assert dated.sector_at(2, 0) == "乙 [ETF F]" and dated.coverage["missing_fine_days"] == [days[2]]
    assert dated.coverage["carried_fine_days"][days[2]] == {"effective":days[1], "reason":"unavailable"}
    assert dated.sector_at(3, 0) == "乙 [ETF F]"
    assert dated.coverage["assigned_stock_days"] == 4 and dated.coverage["proxy_stock_days"] == 3
    assert static.sector_at(0, 0) == "乙" and static.quotes["乙"]["pct"][0] == 3
    assert FinePanel("fine-pit", *args,proxy_mode="static").sector_at(0, 1) == "乙 [ETF F]"
    v7_pit.freeze(proxies / (days[3]+".json"), dict(effective=days[3], observed_at="2022-01-08T01:00:00",
                                                 mapping={"乙":"F"}))
    with pytest.raises(ValueError, match="future observation"):
        FinePanel("fine-pit", *args)


def test_recover_etf_selection_requires_dated_matching_hash(tmp_path):
    report, mapping = tmp_path/"dated.json", tmp_path/"selected.pkl"
    codes = {"行业":"512000.SH"}
    raw = json.dumps(sorted(codes.items()), ensure_ascii=False, separators=(",",":")).encode()
    mapping.write_bytes(pickle.dumps({"行业":{"code":"512000.SH"}}))
    stamp = "2022-01-07T17:05:00+08:00"
    report.write_text(json.dumps({"meta":{"generated_at":stamp,
                       "industry_etf":{"mapping_sha256":hashlib.sha256(raw).hexdigest()}}}),encoding="utf8")
    archive = v7_pit.recover_proxy_observation(report,mapping,tmp_path/"history")
    assert archive.stem == "20220107"
    assert v7_pit.read(archive)["mapping"] == codes
    mapping.write_bytes(pickle.dumps({"行业":{"code":"513000.SH"}}))
    with pytest.raises(ValueError, match="different ETF mapping"):
        v7_pit.recover_proxy_observation(report,mapping,tmp_path/"history")


def test_signal_proxies_follow_switches_by_code_and_require_an_actual_quote(tmp_path):
    archive, saved = tmp_path/"proxies", tmp_path/"fund_quotes"
    saved.mkdir()
    old = dict(code="F_old", dates=["20220103"], name="旧名")
    (saved/"F_old.pkl").write_bytes(pickle.dumps(old))
    current = {"改名行业": dict(code="F_new", dates=["20220107"], name="新基金")}
    for day, stamp, mapping in [("20220104", "2022-01-04", {"行业":"F_old"}),
                                ("20220106", "2022-01-06", {"行业":"F_new", "另一行业":"已退市"})]:
        v7_pit.freeze(archive/(day+".json"), dict(effective=day,observed_at=stamp+"T18:00:00",
                                                 mapping=mapping))
    before, meta = v7_pit.proxies_for_signal("20220103", current, directory=archive, today="20220107")
    assert before == {} and meta["source"] == "no_observed_mapping"
    old_selection, meta = v7_pit.proxies_for_signal("20220105",current,directory=archive)
    assert old_selection == {"行业":old} and meta["effective"] == "20220104"
    new_listing, meta = v7_pit.proxies_for_signal("20220106",current,directory=archive)
    assert new_listing == {} and meta["no_price_history_as_of_signal"] == {"行业":"F_new", "另一行业":"已退市"}
    first_quote, meta = v7_pit.proxies_for_signal("20220107",current,directory=archive)
    assert first_quote == {"行业":current["改名行业"]} and meta["no_price_history_as_of_signal"] == {"另一行业":"已退市"}


def test_fine_quality_uses_past_only_and_eventually_adopts_sustained_new_taxonomy(tmp_path):
    old = {str(i): "old" + str(i%5) for i in range(100)}
    new = {str(i): "new" + str(i%5) for i in range(100)}
    dates = ["20220103","20220104","20220105","20220106","20220107","20220110","20220111"]
    for day, rows in zip(dates,[old,old,old,{"1":"old1"},new,new,new]):
        v7_pit.freeze(tmp_path/(day+".json.gz"), dict(effective=day,source="Tushare.bak_basic",assignments=rows))
    assert v7_pit.query_fine("20220106",tmp_path)[1]["quality"].startswith("stock_coverage")
    assert v7_pit.query_fine("20220107",tmp_path)[0] is None
    assert v7_pit.query_fine("20220110",tmp_path)[1]["quality"].startswith("taxonomy_overlap")
    assert v7_pit.prior_fine("20220110",tmp_path)[0] == old
    assert v7_pit.query_fine("20220111",tmp_path)[0] == new
    assert v7_pit.prior_fine("20220201",tmp_path)[0] is None
