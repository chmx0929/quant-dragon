"""发布盘中主题核心票库：飞书表 + 本地CSV/meta 双写并校验。
输入为独立的静态成员波段库及人工映射。近三次已确认行情按角色和证券保留重叠，
正式发布前核对收盘时点、交易日和行情。飞书读回一致后更新本地表并追加观测档案。--dry-run 仅读本地。
V7 回放独立重建成员和角色，不读取飞书表格。"""

import argparse
import csv
import hashlib
import json
import sys
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from research.theme_intraday.library_table import HEADER, build_rows as library_rows
from research.theme_intraday.library_filter import excluded as exclude_theme
from research.theme_intraday.role_rules import RULESET
from research.theme_intraday.scripts.build_core_history_full import (
    DATA,
    SHANGHAI,
    OUTPUT,
    close_time,
    daily_digest,
    load,
    source_stamps,
    sources_digest,
)

TAB = "核心票库"
LOCAL_CSV = (
    Path(__file__).resolve().parents[1]
    / "research/theme_intraday/core_stock_library.csv"
)
LOCAL_META = (
    Path(__file__).resolve().parents[1]
    / "research/theme_intraday/core_stock_library.meta.json"
)

SNAPSHOTS = DATA / "theme_intraday/core_library"
TYPE_BY_CODE = {}


def excluded(name, code=""):
    return exclude_theme(name, code, TYPE_BY_CODE)


def build_rows(history, master, day):
    return library_rows(history, master, day, TYPE_BY_CODE)


def check_calendar(day, now, provider):
    """当日开市就必须等当天收盘，休市补跑只允许最近的实际交易日。"""
    now = now.astimezone(SHANGHAI)
    closed = close_time(day)
    if now < closed:
        raise ValueError(f"{day} 尚未收盘，不更新核心票库")
    today = now.strftime("%Y%m%d")
    frame = provider.trade_cal(exchange="SSE", start_date=day, end_date=today)
    if frame is None or frame.empty:
        raise ValueError("上交所交易日历不可用")
    dates = {str(r.cal_date): int(r.is_open) for r in frame.itertuples()}
    expected = {
        (closed + timedelta(days=i)).strftime("%Y%m%d")
        for i in range((now.date() - closed.date()).days + 1)
    }
    if (
        len(frame) != len(dates)
        or dates.keys() != expected
        or not set(dates.values()) <= {0, 1}
    ):
        raise ValueError("上交所交易日历不完整，不能确认目标日期")
    if dates[today] and now < close_time(today):
        raise ValueError("当日尚未收盘，不能用上一日快照发布")
    if {d for d, is_open in dates.items() if is_open} != {day}:
        raise ValueError(f"{day} 并非最近交易日，须先取得完整行情并重建核心票库")


def source_rows(frame, day, label):
    """只核对来源，不刷新缓存。日期错、缺值、重复或接口不可用时禁止发布。"""
    if frame is None or frame.empty:
        raise ValueError(f"{day} {label}未就绪")
    rows = {str(r["ts_code"]): r for r in frame.to_dict("records")}
    if len(rows) != len(frame) or any(
        str(r.get("trade_date")) != day for r in rows.values()
    ):
        raise ValueError(f"{day} {label}日期不符或证券重复")
    return rows


def check_publication(history, now, provider):
    """本地历史库只提供构建证据。发布还须核对最近交易日及当天盘后源数据。"""
    day = history["through"]
    proof = history.get("checks") or {}
    if not proof.get("index_closes") or not proof.get("started_at"):
        raise ValueError("缺少盘后构建证据，请先重新构建核心票历史库")
    started = datetime.fromisoformat(proof["started_at"])
    if started.tzinfo is None or not close_time(day) <= started <= now:
        raise ValueError("核心票历史构建时间无效或早于收盘")
    check_calendar(day, now, provider)
    quotes = source_rows(provider.daily(trade_date=day), day, "原价日线")
    factors = source_rows(provider.adj_factor(trade_date=day), day, "复权因子")
    if (
        len(quotes) != proof["stocks"]
        or daily_digest(
            quotes, {c: row.get("adj_factor") for c, row in factors.items()}
        )
        != proof["daily_sha256"]
    ):
        raise ValueError(f"{day} 本地日线、复权因子与盘后原表不一致")
    up = source_rows(
        provider.limit_list_d(trade_date=day, limit_type="U"), day, "涨停池"
    )
    if sorted(up) != proof["limit_up"] or any(
        r.get("limit") != "U" for r in up.values()
    ):
        raise ValueError(f"{day} 本地涨停池与盘后原表不一致")
    indices = source_rows(provider.ths_daily(trade_date=day), day, "同花顺指数")
    # 更新器允许部分失败。同日较早缓存不能凭文件修改时间冒充最终收盘。
    mismatch = [
        code
        for code, close in proof["index_closes"].items()
        if indices.get(code, {}).get("close") != close
    ]
    if mismatch:
        raise ValueError(f"{day} 指数收盘尚未齐备或与盘后原表不一致 {mismatch[:10]}")
    if proof.get("sources") != sources_digest(source_stamps()):
        raise ValueError("本地行情版本已变动，须重新构建核心票库")
    return {
        "started_at": proof["started_at"],
        "stocks": proof["stocks"],
        "indices": len(proof["index_closes"]),
        "limit_up": len(up),
        "sources": proof["sources"],
        "daily_sha256": proof["daily_sha256"],
    }


def verify_remote(rows):
    """读回飞书核心票库，逐行核对与本地 rows 一致（字符串化后比较）。"""
    from scripts.feishu_projects import token as sheet_token
    from scripts.feishu_track_sheet import tenant_token

    token = sheet_token("theme")
    auth = tenant_token()
    req = urllib.request.Request(
        f"https://open.feishu.cn/open-apis/sheets/v3/spreadsheets/{token}/sheets/query",
        headers={"Authorization": "Bearer " + auth},
    )
    with urllib.request.urlopen(req, timeout=60) as response:
        info = json.load(response)
    tab = next(s for s in info["data"]["sheets"] if s["title"] == TAB)
    sid = tab["sheet_id"]
    end = len(rows) + 1
    values = []
    for first in range(1, end + 1, 400):
        last = min(end, first + 399)
        req = urllib.request.Request(
            f"https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/{token}/values/{sid}!A{first}:G{last}",
            headers={"Authorization": "Bearer " + auth},
        )
        with urllib.request.urlopen(req, timeout=60) as response:
            values.extend(json.load(response)["data"]["valueRange"]["values"])
    expected = [HEADER] + [[str(x) for x in row] for row in rows]
    actual = [[str(x) for x in row] for row in values]
    if actual != expected:
        raise RuntimeError(
            f"飞书与本地行不一致: remote={len(actual)} local={len(expected)}"
        )
    return end


def append_snapshot(content, meta):
    """每次真实发布保留一个观测版本。目录只创建一次，元数据最后就位。"""
    stamp = datetime.fromisoformat(meta["generated_at"])
    if stamp.tzinfo is None or stamp < close_time(meta["through"]):
        raise ValueError("核心票归档须使用盘后带时区的实际观测时间")
    if hashlib.sha256(content).hexdigest() != meta["csv_sha256"]:
        raise ValueError("核心票归档校验失败")
    key = (
        stamp.astimezone(SHANGHAI).strftime("%Y%m%dT%H%M%S%f%z")
        + "_"
        + meta["csv_sha256"][:12]
    )
    folder = SNAPSHOTS / meta["through"] / key
    folder.mkdir(parents=True, exist_ok=False)
    archive = {
        k: meta[k]
        for k in ("schema", "through", "rows", "themes", "csv_sha256", "generated_at")
    }
    archive.update(
        ruleset=RULESET,
        observed_at=meta["generated_at"],
        source="static_members_and_manual",
        checks={
            k: meta["checks"][k]
            for k in (
                "started_at",
                "stocks",
                "indices",
                "limit_up",
                "sources",
                "daily_sha256",
            )
        },
    )
    (folder / "core_stock_library.csv").write_bytes(content)
    temporary = folder / "core_stock_library.meta.tmp"
    temporary.write_text(
        json.dumps(archive, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    temporary.rename(folder / "core_stock_library.meta.json")
    return folder


def save_local(rows, through, checks):
    """把飞书同一批 rows 落盘，CSV 与 meta 原子写入；返回摘要。"""
    tmp_csv = LOCAL_CSV.with_suffix(".csv.tmp")
    tmp_meta = LOCAL_META.with_suffix(".json.tmp")
    with tmp_csv.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(HEADER)
        writer.writerows(rows)
    content = tmp_csv.read_bytes()
    digest = hashlib.sha256(content).hexdigest()
    meta = {
        "ruleset": RULESET,
        "schema": HEADER,
        "through": through,
        "rows": len(rows),
        "themes": len({row[0] for row in rows}),
        "csv_sha256": digest,
        "generated_at": datetime.now(SHANGHAI).isoformat(),
        "checks": checks,
        "remote_token": __import__("scripts.feishu_projects", fromlist=["token"]).token(
            "theme"
        ),
        "sheet": TAB,
    }
    tmp_meta.write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    archived = append_snapshot(content, meta)
    tmp_csv.replace(LOCAL_CSV)
    tmp_meta.replace(LOCAL_META)
    return {
        "path": str(LOCAL_CSV),
        "sha256": digest,
        "rows": len(rows),
        "themes": meta["themes"],
        "archive": str(archived),
    }


def ensure_room(api, url, tab, needed):
    """多角色展开后可能超出原工作表容量。仅在正式发布时向末尾追加空行，不删整行。"""
    grid = (tab or {}).get("grid_properties") or {}
    size = int(grid.get("row_count") or 0)
    if (
        size <= 0
        or not tab.get("sheet_id")
        or int(grid.get("column_count") or 0) < len(HEADER)
    ):
        raise ValueError("无法确认核心票库工作表容量，未写入内容")
    for start in range(size, needed, 5000):
        api(
            "POST",
            url + "/dimension_range",
            {
                "dimension": {
                    "sheetId": tab["sheet_id"],
                    "majorDimension": "ROWS",
                    "length": min(needed - start, 5000),
                }
            },
        )
    return size


def publish(rows):
    from scripts.feishu_projects import token as sheet_token
    from scripts.feishu_track_sheet import tenant_token

    token = sheet_token("theme")
    if not token or not rows:
        raise ValueError("缺少目标表或无数据，保留原表")
    auth = tenant_token()

    def api(method, url, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(
            url,
            data=data,
            method=method,
            headers={
                "Authorization": "Bearer " + auth,
                "Content-Type": "application/json",
            },
        )
        with urllib.request.urlopen(req, timeout=60) as response:
            payload = json.load(response)
        if payload.get("code") != 0:
            raise RuntimeError(
                f"飞书写入失败 {payload.get('code')} {payload.get('msg')}"
            )
        return payload["data"]

    url = f"https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/{token}"

    def find_tab():
        info = api(
            "GET",
            f"https://open.feishu.cn/open-apis/sheets/v3/spreadsheets/{token}/sheets/query",
        )
        return next((s for s in info["sheets"] if s["title"] == TAB), None)

    tab = find_tab()
    if tab is None:
        api(
            "POST",
            url + "/sheets_batch_update",
            {"requests": [{"addSheet": {"properties": {"title": TAB, "index": 3}}}]},
        )
        tab = find_tab()
    # 新数据写完才清理多余行，始终限制在本脚本管理的七列。
    values = [HEADER, *rows]
    old_size = ensure_room(api, url, tab, len(values))
    sid = tab["sheet_id"]
    for i in range(0, len(values), 400):
        chunk = values[i : i + 400]
        api(
            "PUT",
            url + "/values",
            {
                "valueRange": {
                    "range": f"{sid}!A{i + 1}:G{i + len(chunk)}",
                    "values": chunk,
                }
            },
        )
    for i in range(len(values), old_size, 400):
        n = min(400, old_size - i)
        api(
            "PUT",
            url + "/values",
            {
                "valueRange": {
                    "range": f"{sid}!A{i + 1}:G{i + n}",
                    "values": [[""] * 7 for _ in range(n)],
                }
            },
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    options = parser.parse_args()
    if not OUTPUT.exists():
        raise SystemExit(
            "请先运行 research/theme_intraday/scripts/build_core_history_full.py"
        )
    data = json.loads(OUTPUT.read_bytes())
    global TYPE_BY_CODE
    meta = load("ths/ths_index.pkl")
    TYPE_BY_CODE = {str(x.get("ts_code")): x.get("type") for x in meta}
    rows = build_rows(data["rows"], load("alt/v7_security_master.pkl"), data["through"])
    local = None
    if not options.dry_run:
        if data.get("ruleset") != RULESET:
            raise ValueError("缺少多角色版盘后构建证据，旧版单角色库仅供核对，请先重建")
        from datahub.rate_limit import get_pro

        checks = check_publication(data, datetime.now(SHANGHAI), get_pro(cache_ttl=0))
        publish(rows)
        verify_remote(rows)
        local = save_local(rows, data["through"], checks)
    print(
        json.dumps(
            {
                "tab": TAB,
                "rows": len(rows),
                "themes": len({r[0] for r in rows}),
                "through": data["through"],
                "ruleset": data.get("ruleset", "legacy-single"),
                "dry_run": options.dry_run,
                "source_verified": not options.dry_run,
                "local": local,
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
