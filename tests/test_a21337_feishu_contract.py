"""飞书年度表契约。拦截全部 HTTP 请求，仅更新内存中的二维表。"""

from copy import deepcopy
import json
from pathlib import Path
import re

import pytest

from config import a21337 as cfg
from online.a21337 import archive, provider as src, report
from scripts import feishu_merged as fm, feishu_projects
from tests.test_a21337_safeguards import history
from tests.test_a21337_consistency import decide
from tests.test_a21337_v4 import panel


class Workbook:
    """模拟飞书创建年度页、按区域写入、回读及响应中断。"""

    def __init__(self, monkeypatch):
        self.tabs = {"v4回测逐笔": [["禁止修改"]]}
        self.writes = []
        self.fail_after_write = None
        self.bad_read = None
        monkeypatch.setattr(feishu_projects, "token", lambda project: report.WORKBOOK)
        monkeypatch.setattr(fm, "tenant_token", lambda: "offline")
        monkeypatch.setattr(fm, "api", self.api)

    def api(self, method, url, tok, body=None):
        assert report.WORKBOOK in url and tok == "offline"
        if url.endswith("sheets/query"):
            assert method == "GET"
            return {
                "data": {
                    "sheets": [
                        {"title": title, "sheet_id": f"tab{i}"}
                        for i, title in enumerate(self.tabs)
                    ]
                }
            }
        if url.endswith("sheets_batch_update"):
            assert method == "POST"
            title = body["requests"][0]["addSheet"]["properties"]["title"]
            assert title not in self.tabs
            self.tabs[title] = []
            return {"code": 0}
        address = (
            url.split("/values/")[1].split("?")[0]
            if method == "GET"
            else body["valueRange"]["range"]
        )
        m = re.fullmatch("tab([0-9]+)!A([0-9]+):([A-Z])([0-9]+)", address)
        i, start, cols, end = m.groups()
        title = list(self.tabs)[int(i)]
        assert title != "v4回测逐笔"
        tab = self.tabs[title]
        start, end, width = int(start) - 1, int(end), ord(cols) - 64
        if method == "GET":
            rows = deepcopy([r[:width] for r in tab[start:end]])
            if self.bad_read == title and title in self.writes:
                rows[-1][0] = "被改动"
            return {"data": {"valueRange": {"values": rows, "range": address}}}
        assert method == "PUT" and len(body["valueRange"]["values"]) == end - start
        assert start == len(tab) or (title.startswith("限价漏斗") and start == 0)
        tab[start:end] = deepcopy(body["valueRange"]["values"])
        self.writes.append(title)
        if title == self.fail_after_write:
            self.fail_after_write = None
            raise TimeoutError("写入已生效，响应丢失")
        return {"code": 0}


def layers(day):
    return report.funnel_rows(decide(panel(day=day)))


def test_latest_only_does_not_roll_back_and_detects_same_date_conflict(monkeypatch):
    wb = Workbook(monkeypatch)
    title = "限价漏斗2027"
    args = [fm, report.WORKBOOK, "offline", title, report.FUNNEL_COLUMNS]
    first, latest = layers("20270301"), layers("20270302")
    report.append(*args, first)
    report.append(*args, latest)
    report.append(*args, latest)
    report.append(*args, first)
    assert wb.writes == [title, title]
    assert wb.tabs[title] == [report.FUNNEL_COLUMNS, *latest]
    changed = deepcopy(latest)
    changed[-1][-1] = "另一份内容"
    with pytest.raises(src.InputError, match="冲突"):
        report.append(*args, changed)
    with pytest.raises(src.InputError, match="缺层"):
        report.append(*args, latest[:-1])
    with pytest.raises(src.InputError, match="年份"):
        report.append(*args, layers("20280103"))
    assert wb.writes == [title, title]


@pytest.mark.parametrize("key", ["", "  ", " m1", "m1"])
def test_invalid_or_duplicate_archival_key_stops_append(monkeypatch, key):
    wb = Workbook(monkeypatch)
    title = "限价晨核2026"
    columns = ["档案", "内容"]
    wb.tabs[title] = [columns, ["m1", "原件"], [key, "旧记录"]]
    with pytest.raises(src.InputError, match="档案键"):
        report.append(fm, report.WORKBOOK, "offline", title, columns, ["m2", "新记录"])
    assert wb.writes == []


@pytest.mark.parametrize(
    "reply",
    [
        {},
        {"data": {"valueRange": {}}},
        {"data": {"valueRange": {"values": None}}},
        {"data": {"valueRange": {"values": [["x", "y", "z"]]}}},
        {"data": {"valueRange": {"range": "wrong!A1:B1", "values": []}}},
    ],
)
def test_invalid_api_payload_cannot_look_like_an_empty_sheet(monkeypatch, reply):
    monkeypatch.setattr(fm, "api", lambda *args: reply)
    with pytest.raises(RuntimeError):
        fm.read("tab", "t", "t", 2, 3)


def test_ambiguous_sheet_id_rejected(monkeypatch):
    monkeypatch.setattr(
        fm,
        "list_tabs",
        lambda *args: [
            {"title": "title", "sheet_id": "one"},
            {"title": "title", "sheetId": "two"},
        ],
    )
    with pytest.raises(RuntimeError, match="重复"):
        fm.ensure_tab("t", "t", "title")


def test_plan_then_holdings_then_funnel_idempotent_on_lost_response(
    tmp_path, monkeypatch
):
    days, invoke, live = history(tmp_path, monkeypatch)
    monkeypatch.setattr(src, "LIVE", live)
    wb = Workbook(monkeypatch)
    wb.fail_after_write = "限价漏斗2026"
    invoke("morning", days[1], publish=report.publish)
    with pytest.raises(src.InputError, match="飞书核验失败"):
        invoke("plan", days[1], publish=report.publish)
    assert wb.writes == ["限价晨核2026", "限价计划2026", "限价持仓2026", "限价漏斗2026"]
    record = invoke("plan", days[1], publish=report.publish)
    assert len(wb.writes) == 4
    assert len(wb.tabs["限价持仓2026"]) == 2
    assert len(wb.tabs["限价漏斗2026"]) == 11
    assert wb.tabs["v4回测逐笔"] == [["禁止修改"]]
    record.pop("sha256")
    record["warning"] = "离线改写"
    record["sha256"] = archive.hash_record(record)
    with pytest.raises(src.InputError, match="本机正式封存"):
        report.publish(record)
    assert len(wb.writes) == 4


def test_failed_morning_readback_never_authorizes_a_fill(tmp_path, monkeypatch):
    days, invoke, live = history(tmp_path, monkeypatch)
    monkeypatch.setattr(src, "LIVE", live)
    wb = Workbook(monkeypatch)
    invoke("morning", days[1], publish=report.publish)
    invoke("plan", days[1], publish=report.publish)
    wb.bad_read = "限价晨核2026"
    # 只在本次写入后模拟回读错误。
    wb.writes.clear()
    with pytest.raises(src.InputError, match="回读未通过"):
        invoke("morning", days[2], publish=report.publish)
    assert not archive.dispatch_path(live, days[2]).exists()
    assert len(wb.tabs["限价晨核2026"]) == 3
    day2 = invoke("plan", days[2], publish=report.publish)
    assert day2["events"][0]["kind"] == "取消"
    assert not day2["account"]["positions"]
    assert "取消新买" in wb.tabs["限价持仓2026"][-1][3]


def test_cross_day_feishu_holding_and_sale_tracking(tmp_path, monkeypatch):
    days, invoke, live = history(tmp_path, monkeypatch)
    monkeypatch.setattr(src, "LIVE", live)
    wb = Workbook(monkeypatch)
    for day in days[1:7]:
        invoke("morning", day, publish=report.publish)
        invoke("plan", day, publish=report.publish)
    holdings = wb.tabs["限价持仓2026"]
    assert (
        len(holdings)
        == len(wb.tabs["限价计划2026"])
        == len(wb.tabs["限价晨核2026"])
        == 7
    )
    assert "模型买入" in holdings[2][1] and "待卖" in holdings[2][2]
    for deferred, row in enumerate(holdings[3:6], 1):
        assert "延卖" in row[1] and f"已延 {deferred} 日" in row[2]
        assert "平台突破" in row[2] and days[2] in row[2]
    assert (
        "模型卖出" in holdings[6][1]
        and holdings[6][2] == "空仓"
        and holdings[6][6] == "1"
    )
    assert {r[0] for r in wb.tabs["限价漏斗2026"][1:]} == {days[6]}
    assert archive.inspect_chain(live)["confirmed_dispatches"] == 5
    wb.tabs["限价漏斗2026"] = []
    report.publish(archive.read(live, "plan", days[1]))
    assert wb.tabs["限价漏斗2026"] == []


def test_real_first_run_keys_and_saved_cells(monkeypatch):
    source = Path("artifacts/feishu_cleanup_20261217/after_current_tabs.json")
    if (
        not source.is_file()
        or not (src.CACHE / "snapshot" / cfg.FIRST_RUN / "funnel_v4.json").is_file()
    ):
        pytest.skip("缺本机飞书历史备份")
    wb = Workbook(monkeypatch)
    wb.tabs.update({s["title"]: s["rows"] for s in json.loads(source.read_bytes())})
    first = archive.read(src.LIVE, "plan", cfg.FIRST_RUN)
    plan, _, holdings = report.tables(first)
    for title, cols, row in (plan, holdings):
        assert wb.tabs[title][0][: len(cols)] == cols
        assert [r[0] for r in wb.tabs[title][1:]] == [
            "plan_20261217",
            "plan_20261217_v4",
        ]
        assert wb.tabs[title][2][: len(cols)] == [str(x) for x in row]
    if archive.address(src.LIVE, "plan", cfg.EFFECTIVE).exists():
        # GH45 切换后旧账禁发，17 日的历史单元格照旧离线逐一核验。
        with pytest.raises(src.InputError, match="v4 已归档"):
            report.publish(first)
        assert not wb.writes


@pytest.mark.parametrize(
    "title", ["v4回测逐笔", "限价计划2026副本", "限价晨核", "限价持仓XXXX"]
)
def test_no_nonannual_task_sheet_creation(monkeypatch, title):
    wb = Workbook(monkeypatch)
    with pytest.raises(src.InputError, match="非任务"):
        report.append(fm, report.WORKBOOK, "offline", title, ["档案"], ["test"])
    assert list(wb.tabs) == ["v4回测逐笔"] and not wb.writes


def test_handoff_day_export_matches_rendered_cells():
    import csv

    if not archive.address(src.LIVE, "plan", cfg.EFFECTIVE).is_file():
        pytest.skip("无首份常规收盘原件")
    original = archive.read(src.LIVE, "plan", cfg.EFFECTIVE)
    with (src.ROOT / "docs/A21337_FUNNEL_20261218.csv").open(
        encoding="utf-8-sig", newline=""
    ) as stream:
        assert list(csv.reader(stream)) == [
            report.FUNNEL_COLUMNS,
            *report.funnel_rows(original),
        ]
