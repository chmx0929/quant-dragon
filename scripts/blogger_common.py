"""博主项目专用。证券代码在行情、状态和新台账中统一为交易所全码。"""

from __future__ import annotations

import json
import math
import pickle
import re
import urllib.request
from pathlib import Path

from config.v7 import is_excluded_code
from engine.v7_universe import eligible, stock_name

ROOT = Path(__file__).resolve().parents[1]
KOL = ROOT / "artifacts/weibo_kol"
LEDGER = KOL / "blogger_ledger.jsonl"


def load_pickle(path):
    with (ROOT / path).open("rb") as f:
        return pickle.load(f)


def full_code(value):
    """只接收沪深主板的六位代码或匹配交易所的全码。"""
    s = str(value).strip().upper()
    m = re.fullmatch(r"([0-9]{6})(?:\.(SH|SZ))?", s)
    if not m:
        return ""
    code, suffix = m.groups()
    exchange = "SH" if code.startswith("6") else "SZ"
    result = code + "." + exchange
    return result if suffix in (None, exchange) and not is_excluded_code(result) else ""


def eligible_name(name):
    name = "".join(str(name or "").upper().split())
    return bool(name) and "ST" not in name and "退" not in name


def names_on_day(master, day):
    """离线板块追踪按行情末日复原资格，不以更新日或历史简称代替。"""
    if master["through"] < day:
        raise ValueError("证券主表落后于板块行情，保留上次输出")
    return {
        code: name
        for code in master["stocks"]
        if eligible(master, code, day) and eligible_name(name := stock_name(master, code, day))
    }


def live_names(day):
    """盘中扫描在已有文件锁内调用。每天只取一次日历和在市名单，休市返回空。"""
    path = KOL / "intraday_universe.json"
    if path.exists():
        saved = json.loads(path.read_text(encoding="utf-8"))
        if saved.get("day") == day:
            if saved.get("closed") is True:
                return {}
            if saved.get("names"):
                return saved["names"]

    from datahub.rate_limit import get_pro

    pro = get_pro()
    cal = pro.trade_cal(exchange="SSE", start_date=day, end_date=day)
    if cal is None or len(cal) != 1 or str(cal.iloc[0]["cal_date"]) != day:
        raise RuntimeError(f"交易日历无法确认 {day}")
    status = str(cal.iloc[0]["is_open"])
    if status not in {"0", "1"}:
        raise RuntimeError(f"交易日历状态异常 {day}")
    names = {}
    if status == "1":
        frame = pro.stock_basic(exchange="", list_status="L", fields="ts_code,name,market,list_date")
        if frame is None or frame.empty:
            raise RuntimeError("无法取得当日在市名单")
        for r in frame.fillna("").itertuples():
            code, name = full_code(r.ts_code), str(r.name).strip()
            if code and r.market == "主板" and r.list_date and r.list_date <= day and eligible_name(name):
                names[code] = name
        if not names:
            raise RuntimeError("当日主板非 ST 名单为空，保留上次输出")
    tmp = path.with_suffix(".tmp")
    tmp.write_text(
        json.dumps({"day": day, "closed": status == "0", "names": names}, ensure_ascii=False),
        encoding="utf-8",
    )
    tmp.replace(path)
    return names


def valid_price(value):
    return value is not None and math.isfinite(value) and value > 0


def event_key(event):
    # 首批台账用 URL 作为 mid，后来改成数字 id。跨版本回放只计一次。
    mid = event.get("mid") or (event.get("url") or "").rstrip("/").split("/")[-1]
    return "|".join(
        (
            event["date"],
            event["blogger"],
            str(mid or event["time"]),
            full_code(event["code"]),
            event["direction"],
        )
    )


def read_events(path):
    seen = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        event = json.loads(line)
        key = event_key(event)
        if key not in seen:
            seen.add(key)
            yield event


def sync_table(title, header, rows, min_rows):
    """整页刷新博主专属页签。范围与写入行数一致，API 错误使任务失败。"""
    from scripts.feishu_projects import token
    from scripts.feishu_track_sheet import tenant_token

    project = token("blogger")
    if not project or project == token("p01"):
        raise ValueError("博主项目表格未正确配置")
    auth = tenant_token()
    base = f"https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/{project}"

    def api(method, url, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(
            url,
            data=data,
            method=method,
            headers={"Authorization": "Bearer " + auth, "Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=30) as response:
            result = json.load(response)
        if result.get("code") != 0:
            raise RuntimeError(f"博主表 {title} 写入失败 {result.get('code')} {result.get('msg')}")
        return result

    def sheets():
        url = base.replace("/v2/", "/v3/") + "/sheets/query"
        return api("GET", url)["data"]["sheets"]

    tabs = sheets()
    tab = next((s for s in tabs if s["title"] == title), None)
    if tab is None:
        api(
            "POST",
            base + "/sheets_batch_update",
            {"requests": [{"addSheet": {"properties": {"title": title, "index": len(tabs)}}}]},
        )
        tab = next(s for s in sheets() if s["title"] == title)
    sid = tab["sheet_id"]
    width = len(header)
    values = [header, *rows]
    grid_size = (tab.get("grid_properties") or {}).get("row_count", 0)
    count = max(len(values), min_rows, grid_size)
    # 不在 JSON 中发送 NaN / null，确保待回测值和旧尾行被清空。
    for start in range(0, count, 1000):
        end = min(count, start + 1000)
        block = [["" if cell is None else cell for cell in row] for row in values[start:end]]
        block.extend([[""] * width] * (end - start - len(block)))
        api(
            "PUT",
            base + "/values",
            {"valueRange": {"range": f"{sid}!A{start + 1}:{chr(64 + width)}{end}", "values": block}},
        )
