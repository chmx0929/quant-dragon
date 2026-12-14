"""P01 唯一线上写表入口。原八页迁移，附加角色库/角色历史；备份后按区域写入并回读，禁止清空其他工作表。"""

from __future__ import annotations

import argparse
import csv
from datetime import datetime
import gzip
import hashlib
import json
from pathlib import Path
import sys

from filelock import FileLock
from config import roles_online as rule
from engine import v7_ledger, v7_universe
from scripts import feishu_merged as fm
from scripts.feishu_v7_record import strategy_rows
from scripts.feishu_strategy_library_sync import library_rows
from .exit_v7 import _atomic_json
from .roles_account import account, fingerprint
from .roles_archive import digest, read_json, snapshot
from .roles_data import ROOT, read
from .roles_refresh import SH

PROFILE = rule.RULE_PROFILE
BASE = ROOT / "artifacts/role_live_20261213"
DEPLOYMENT = BASE / "deployment"
BACKUP = DEPLOYMENT / "p01_before.json"
LOCK = ROOT / "data/live/v7/roles/sheet.lock"


def cleaned_path():
    return DEPLOYMENT / "p01_cleaned.json"
TABS = (
    "每日信号",
    "选股漏斗",
    "持仓监控",
    "策略说明",
    "逐笔明细",
    "前向对照",
    "策略实验清单",
    "运行日志",
)
SIGNALS, FUNNEL, POSITIONS, STRATEGY, TRADES, SHADOW, LIBRARY, LOG = TABS
ROLE_TAB = "角色库"
ROLE_COLUMNS = [
    "基准日",
    "行情段",
    "起点日",
    "确认日",
    "成员数",
    "代码",
    "名称",
    "角色",
    "锚点",
    "区间涨幅%",
    "行业",
    "核心主题",
]
ROLE_WAVES = 20
ROLE_HISTORY_TAB = "角色历史"
ROLE_HISTORY_COLUMNS = [
    "行情段",
    "起点日",
    "确认日",
    "成员数",
    "区间涨幅%",
    "锚点",
    "龙头",
    "中军",
    "弹性",
    "小弟",
    "行业分布",
    "核心主题",
]
CORE_LIBRARY = ROOT / "research/selection_lab/core_annotations.csv"
INDUSTRY_MAP = ROOT / "research/selection_lab/industry_map.pkl"
HISTORY = "切换前历史（不执行）"
ORIGINAL_ORDERS = (
    ROOT
    / "artifacts/role_lab_20261213/verified/interaction/conditioned/evidence"
    / rule.REFERENCE
    / "orders.csv"
)
ORDERS_HASH = "c58a9305f44c969bba03a3c117403c3eb61b42a7d1ac024812844a1a4a908c59"
SIGNAL_COLUMNS = [
    "基准日",
    "市场",
    "股票名称",
    "代码",
    "买点",
    "涨幅%",
    "成交额(亿)",
    "行业",
    "板块ETF",
    "所属概念",
    "估计放弃线(元)",
    "开盘计划",
    "档案",
    "开盘日",
    "角色",
    "锁定群/确认日",
    "排序",
    "卖出或暂停",
    "规则指纹",
]
POSITION_COLUMNS = [
    "代码",
    "名称",
    "买入日",
    "买入原价",
    "收盘原价",
    "股数",
    "持有交易日(含买入日)",
    "账户状态",
    "待卖尝试日",
    "卖点状态",
    "基准日",
    "档案",
    "首个卖点日",
    "群号",
    "回撤%",
]
FUNNEL_COLUMNS = ["基准日", "层级", "规则", "剩余", "剔除（≤9 只列代码）", "档案"]
TRADE_COLUMNS = [
    "来源",
    "买入日",
    "卖出日",
    "代码",
    "名称",
    "板块",
    "买入原价",
    "卖出原价",
    "毛收益%",
    "扣费净收益%",
    "买卖间隔交易日",
    "退出原因",
    "触发规则",
    "档案",
    "信号日",
    "触发日",
    "群号",
    "口径",
]


def compact(rows):
    result = []
    for row in rows:
        r = ["" if x is None else x for x in (row or [])]
        while r and r[-1] == "":
            r.pop()
        result.append(r)
    while result and not result[-1]:
        result.pop()
    return result


def equal(a, b):
    return compact(a) == compact(b)


class Workbook:
    """只访问独立的 P01 工作簿。拒绝同名、未知布局或公式单元格被扁平改写。"""

    def __init__(self):
        self.key, self.token = fm.cfg_token("p01")
        self.book_id = hashlib.sha256(self.key.encode()).hexdigest()
        self.base = (
            f"https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/{self.key}/values"
        )
        tabs = fm.list_tabs(self.key, self.token)
        self.tabs = {x["title"]: x for x in tabs}
        extra = set(self.tabs) - set(TABS) - {ROLE_TAB, ROLE_HISTORY_TAB}
        if not set(TABS).issubset(self.tabs) or extra:
            raise ValueError("P01 页签不符，拒绝写入")

    def ensure_role_tab(self):
        """角色库为附加页；不存在时新建，不改变原 8 页迁移凭证。"""
        if ROLE_TAB in self.tabs:
            return
        fm.ensure_tab(self.key, self.token, ROLE_TAB, len(self.tabs))
        self.tabs = {x["title"]: x for x in fm.list_tabs(self.key, self.token)}

    def ensure_tab(self, name):
        if name in self.tabs:
            return
        fm.ensure_tab(self.key, self.token, name, len(self.tabs))
        self.tabs = {x["title"]: x for x in fm.list_tabs(self.key, self.token)}

    def ensure_extra_capacity(self, name, needed):
        """附加页多行展开可能超过默认行数；只向末尾追加空行。"""
        tab = self.tabs[name]
        grid = (tab or {}).get("grid_properties") or {}
        size = int(grid.get("row_count") or 0)
        if size <= 0 or not tab.get("sheet_id"):
            raise ValueError("无法确认角色库页容量")
        for start in range(size, needed, 5000):
            fm.api(
                "POST",
                f"https://open.feishu.cn/open-apis/sheets/v2/spreadsheets/{self.key}/dimension_range",
                self.token,
                {
                    "dimension": {
                        "sheetId": tab["sheet_id"],
                        "majorDimension": "ROWS",
                        "length": min(needed - start, 5000),
                    }
                },
            )
        self.tabs = {x["title"]: x for x in fm.list_tabs(self.key, self.token)}

    def ensure_role_capacity(self, needed):
        self.ensure_extra_capacity(ROLE_TAB, needed)

    def get(self, name):
        tab = self.tabs[name]
        grid = tab["grid_properties"]
        col = chr(64 + min(26, grid["column_count"]))
        end = min(400, grid["row_count"])
        while True:
            url = (
                f"{self.base}/{tab['sheet_id']}!A1:{col}{end}?valueRenderOption=Formula"
            )
            values = fm.api("GET", url, self.token)["data"]["valueRange"]["values"]
            rows = compact(values)
            if len(rows) < end or end == grid["row_count"]:
                break
            end = min(grid["row_count"], end + 400)
        if not rows or any(
            not isinstance(v, (str, int, float)) or str(v).startswith("=")
            for row in rows
            for v in row
        ):
            raise ValueError(f"{name} 无有效内容或存在公式、富文本，暂停写入")
        return rows

    def check_capacity(self, name, before, after):
        """预览和安装用同一套检查，写第一页前确认所有页的行列都够用。"""
        if not after:
            raise ValueError(f"{name} 不允许清空")
        size = self.tabs[name]["grid_properties"]
        width = max(len(r) for r in before + after)
        count = max(len(before), len(after))
        if width > min(26, size["column_count"]) or count > size["row_count"]:
            raise ValueError(f"{name} 当前页容量不足，至少需要 {count} 行 {width} 列")
        return width, count

    def put(self, name, before, after, *, check_first=True):
        after = compact(after)
        if equal(before, after):
            return
        tab = self.tabs[name]
        width, count = self.check_capacity(name, before, after)
        if check_first and not equal(self.get(name), before):
            raise ValueError(f"{name} 同时被修改，暂停写入")
        # 跳过相同的表头和尾部，保留未变动的区域及格式。
        start = next(i for i in range(count) if before[i : i + 1] != after[i : i + 1])
        stop = count
        if len(before) == len(after):
            while stop > start and before[stop - 1] == after[stop - 1]:
                stop -= 1
        rows = [r + [""] * (width - len(r)) for r in after[start:stop]]
        rows.extend([[""] * width for _ in range(stop - start - len(rows))])
        area = f"{tab['sheet_id']}!A{start + 1}:{chr(64 + width)}{stop}"
        fm.api(
            "PUT",
            self.base,
            self.token,
            {"valueRange": {"range": area, "values": rows}},
        )
        if not equal(self.get(name), after):
            raise ValueError(f"{name} 写入后回读不一致")

    def put_chunked(self, name, before, after, *, chunk=500):
        """大表分块写入，避免单次请求过大；整表回读仍做一致性校验。"""
        after = compact(after)
        if equal(before, after):
            return
        tab = self.tabs[name]
        width, count = self.check_capacity(name, before, after)
        if before and not equal(self.get(name), before):
            raise ValueError(f"{name} 同时被修改，暂停写入")
        for start in range(0, len(after), chunk):
            block = after[start : start + chunk]
            rows = [r + [""] * (width - len(r)) for r in block]
            area = (
                f"{tab['sheet_id']}!A{start + 1}:"
                f"{chr(64 + width)}{start + len(rows)}"
            )
            fm.api(
                "PUT",
                self.base,
                self.token,
                {"valueRange": {"range": area, "values": rows}},
            )
        if len(after) < len(before):
            for start in range(len(after), len(before), chunk):
                n = min(chunk, len(before) - start)
                area = (
                    f"{tab['sheet_id']}!A{start + 1}:"
                    f"{chr(64 + width)}{start + n}"
                )
                fm.api(
                    "PUT",
                    self.base,
                    self.token,
                    {"valueRange": {"range": area, "values": [[""] * width for _ in range(n)]}},
                )
        if not equal(self.get(name), after):
            raise ValueError(f"{name} 写入后回读不一致")

    def backup(self):
        if not BACKUP.exists():
            source = {name: self.get(name) for name in TABS}
            doc = dict(
                at=datetime.now(SH).isoformat(timespec="seconds"),
                workbook=self.book_id,
                sha256=digest(source),
                tabs=source,
            )
            _atomic_json(BACKUP, doc)
        doc = read_json(BACKUP)
        if doc["workbook"] != self.book_id or digest(doc["tabs"]) != doc["sha256"]:
            raise ValueError("原工作簿或本地备份指纹不符")
        return doc["tabs"]

    def installed(self):
        """日常同步须命中已完成迁移的那一张表。缺少凭证时不创建新备份。"""
        receipt = DEPLOYMENT / "p01_installed.json"
        if not BACKUP.is_file() or not receipt.is_file():
            raise ValueError("缺少迁移凭证，请先核验 P01 工作簿")
        record = read_json(receipt)
        if (
            record.get("ok") is not True
            or record.get("profile") != PROFILE
            or record.get("sha256") != rule.params_snapshot()["sha256"]
            or record.get("backup_sha256") != digest(self.backup())
            or self.get(SIGNALS)[0] != SIGNAL_COLUMNS
        ):
            raise ValueError("P01 工作簿与迁移凭证不一致")


def file_hash(path: Path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def validated_orders():
    """只在迁移时读取离线复算与冻结证据，正式信号不消费任何研究文件。"""
    folder = BASE / "acceptance"
    audit = read_json(folder / "verified.json")
    if (
        audit["profile"]["sha256"] != rule.params_snapshot()["sha256"]
        or audit["closed"] != 96
        or audit["wins"] != 54
        or audit["days"] != 1192
        or audit["max_nav_error"] > 1e-10
        or round(audit["net_pct"], 2) != 1255.99
        or round(audit["dd_pct"], 2) != 21.62
        or any(file_hash(folder / f"{k}.csv") != v for k, v in audit["files"].items())
        or file_hash(ORIGINAL_ORDERS) != ORDERS_HASH
    ):
        raise ValueError("角色回放证据与部署参数不符")
    live_dir = ROOT / "data/live/v7/roles"
    boot = read_json(live_dir / "bootstrap_20261211.json")
    if (
        not boot["verified_with_feed"]
        or boot["sha256"] != audit["profile"]["sha256"]
        or file_hash(live_dir / "book_20261211.json.gz") != boot["book"]["sha256"]
    ):
        raise ValueError("底库未通过验收")
    with (folder / "orders.csv").open(encoding="utf-8-sig") as fp:
        verified = list(csv.DictReader(fp))
    with ORIGINAL_ORDERS.open(encoding="utf-8-sig") as fp:
        original = list(csv.DictReader(fp))
    master = read(v7_universe.CACHE)
    rows = []
    for v, r in zip(verified, original, strict=True):
        if any(
            r[k] != v[k]
            for k in ("signal", "code", "entry", "exit_signal", "exit", "reason")
        ):
            raise ValueError("回放订单不符")
        if not r["exit"]:
            continue
        if abs(float(v["net"]) - float(r["net"])) > 1e-11:
            raise ValueError("回放收益不符")
        a, b = float(r["entry_raw"]), float(r["exit_raw"])
        gross = b * float(r["exit_factor"]) / (a * float(r["entry_factor"])) - 1
        reason = {2: "收盘回撤", 3: "持有到期", 4: "锁定群走弱"}[
            int(float(r["reason"]))
        ]
        code = r["code"]
        rows.append(
            [
                "角色回放",
                r["entry"],
                r["exit"],
                code,
                v7_universe.stock_name(master, code, r["entry"]),
                r["sector"],
                a,
                b,
                round(100 * gross, 5),
                round(100 * float(v["net"]), 5),
                int(float(r["hold"])),
                reason,
                "12/4/19",
                PROFILE,
                r["signal"],
                r["exit_signal"],
                r["group"],
                "含选参期，收益按原价与各日因子计算",
            ]
        )
    if len(rows) != 96:
        raise ValueError("角色已平仓笔数不符")
    return rows[::-1]


def tag(rows, offset, value):
    result = []
    for r in rows:
        if len(r) > offset:
            raise ValueError("旧表在新增列已有内容，请先对照备份")
        result.append(r + [""] * (offset - len(r)) + [value] if r else [])
    return result


def historical_signals(tabs):
    sigs = tag(tabs[SIGNALS][1:], 12, HISTORY)
    for row in sigs:
        if row:
            row[11] = (str(row[11]) + " · " if row[11] else "") + "历史不执行"
    return sigs


def initial_tables(tabs):
    """迁移保留归档区，首次只记录切换事实，绝不预填未来信号或成交。"""
    if any(
        tabs[n][0][0] != h
        for n, h in zip(
            TABS,
            ("基准日", "基准日", "代码", "项目", "来源", "日期", "编号", "时间"),
            strict=True,
        )
    ) or {r[0] for r in tabs[LIBRARY][2:]} - {r[0] for r in library_rows()[2:]}:
        raise ValueError("旧表结构与部署方案不符")
    history = [[HISTORY, "以下保留切换前记录，原拟买计划失效。"]]
    n = len(account(ROOT, datetime.now(SH).strftime("%Y%m%d"))[0]["derived"])
    initial = ["待首次收盘" if n else "登记空仓", "仅按已登记成交核对，未查询券商。"]
    book = validated_orders()
    return {
        STRATEGY: strategy_rows()
        + history
        + [[("旧档 · " + str(r[0])), *r[1:]] if r else [] for r in tabs[STRATEGY]],
        SIGNALS: [SIGNAL_COLUMNS] + historical_signals(tabs),
        FUNNEL: [
            FUNNEL_COLUMNS,
            ["待首次收盘", "角色单仓", "2026-12-14 收盘后启用，旧候选不可执行。"],
        ]
        + history
        + tabs[FUNNEL],
        POSITIONS: [POSITION_COLUMNS, initial] + history + tabs[POSITIONS],
        TRADES: [TRADE_COLUMNS]
        + book
        + tag(tabs[TRADES][1:], 13, "旧档研究或登记（按来源列）"),
        SHADOW: [tabs[SHADOW][0] + ["状态"]]
        + tag(tabs[SHADOW][1:], 10, "切换前影子，已停更"),
        LIBRARY: library_rows(),
    }


def log_lines(rows, label, status, note, now):
    if not rows or rows[0][0] != "时间":
        raise ValueError("运行日志缺少表头")
    key = now.strftime("%Y-%m-%d %H:%M")
    logs = [[key, label, status, note]] + [
        r for r in rows[1:] if r and r[:2] != [key, label]
    ]
    # 本页限 400 行。旧版仅留 7 天，本版保留原记录和最近的角色运行。
    return [rows[0]] + logs[:399]


def log_result(label, status, note, *, wb=None):
    if wb is None:
        LOCK.parent.mkdir(parents=True, exist_ok=True)
        with FileLock(str(LOCK), timeout=3):
            wb = Workbook()
            wb.installed()
            return log_result(label, status, note, wb=wb)
    old = wb.get(LOG)
    wb.put(LOG, old, log_lines(old, label, status, note, datetime.now(SH)))


def install(wb, *, preview=False):
    tabs = wb.backup()
    expected = initial_tables(tabs)
    remote = {k: wb.get(k) for k in expected}
    for name, before in remote.items():
        if not equal(before, tabs[name]) and not equal(before, expected[name]):
            raise ValueError(f"{name} 已产生其他内容，拒绝回写初始版本")
    remote[LOG] = wb.get(LOG)
    msg = f"{PROFILE}，96 笔回放已核验，12 月 14 日晨仅提示。无交易指令。"
    label = "P01 角色工作簿迁移"
    logged = any(len(r) > 3 and r[1] == label and r[3] == msg for r in remote[LOG])
    expected[LOG] = (
        remote[LOG]
        if logged
        else log_lines(remote[LOG], label, "ok", msg, datetime.now(SH))
    )
    if not logged and len(expected[LOG]) <= len(remote[LOG]):
        raise ValueError("运行日志迁移会挤掉历史行，请先核实可用容量")
    for name, target in expected.items():
        wb.check_capacity(name, remote[name], target)
    if preview:
        return dict(
            preview=True,
            backup_sha256=digest(tabs),
            rows={k: len(v) for k, v in expected.items()},
            capacity_checked=len(expected),
        )
    for name, target in expected.items():
        wb.put(name, remote[name], target, check_first=True)
    receipt = verify(wb)
    _atomic_json(DEPLOYMENT / "p01_installed.json", receipt)
    return receipt


def verify(wb):
    """从远端读取全部受管区域核对新旧分区，不申请新建表格。"""
    tabs = {name: wb.get(name) for name in TABS}
    if (
        tabs[SIGNALS][0] != SIGNAL_COLUMNS
        or tabs[FUNNEL][0] != FUNNEL_COLUMNS
        or tabs[POSITIONS][0] != POSITION_COLUMNS
        or tabs[TRADES][0] != TRADE_COLUMNS
        or not equal(tabs[STRATEGY][: len(strategy_rows())], strategy_rows())
        or (not cleaned_path().is_file() and not equal(tabs[LIBRARY], library_rows()))
        or tabs[SHADOW][0][-1] != "状态"
        or tabs[LOG][0][0] != "时间"
    ):
        raise ValueError("角色档案或工作表版本不符")
    if not BACKUP.exists():
        raise ValueError("本机缺迁移前备份，无法核实旧行")
    old = wb.backup()
    replay = [r for r in tabs[TRADES] if r and r[0] == "角色回放"]
    if not equal(replay, validated_orders()):
        raise ValueError("角色回放行缺失或发生变化")
    if not cleaned_path().is_file():
        for name, history in (
            (SIGNALS, historical_signals(old)),
            (TRADES, tag(old[TRADES][1:], 13, "旧档研究或登记（按来源列）")),
            (SHADOW, tag(old[SHADOW][1:], 10, "切换前影子，已停更")),
            (
                STRATEGY,
                [["旧档 · " + str(r[0]), *r[1:]] if r else [] for r in old[STRATEGY]],
            ),
        ):
            if history and not equal(tabs[name][-len(history) :], history):
                raise ValueError(f"{name} 迁移前历史记录核验失败")
        for name in (POSITIONS, FUNNEL):
            if not equal(tabs[name][-len(old[name]) :], old[name]):
                raise ValueError(f"{name} 缺少迁移前记录")
    # 迁移时不得预填计划。以后每一行都须来自本机已经提交的当日快照。
    new_count = max(0, len(tabs[SIGNALS]) - len(old[SIGNALS]))
    last = None
    for row in tabs[SIGNALS][1 : 1 + new_count]:
        day = str(row[0]) if row else ""
        if (
            len(day) != 8
            or not day.isdigit()
            or not rule.active(day)
            or (last and day >= last)
            or not (ROOT / "data/live" / f"daily_{day}.json").is_file()
            or not equal([row], [signal_row(snapshot(day, ROOT))])
        ):
            raise ValueError("每日信号含未归档、重复或与正式快照不符的计划")
        last = day
    return dict(
        ok=True,
        profile=PROFILE,
        sha256=rule.params_snapshot()["sha256"],
        observed_at=datetime.now(SH).isoformat(timespec="seconds"),
        backup_sha256=digest(old),
        rows={k: len(v) for k, v in tabs.items()},
        replay=len(replay),
        previous_backtest=sum(1 for r in tabs[TRADES] if r and r[0] == "回测"),
        initial_signals=len(old[SIGNALS]) - 1,
        archived_signals=new_count,
        initial_shadow=sum(bool(r) for r in old[SHADOW][1:-1]),
        snapshots={k: digest(v) for k, v in tabs.items()},
    )


def signal_row(payload):
    ctx = payload["context"]
    day = payload["date"]
    plan = ctx["entry_plan"]
    pick = next(iter(payload["candidates"]), {})
    peer = pick.get("peer", {})
    lock = pick.get("peer_lock")
    mode = plan["mode"]
    note = (
        "次日仅核对首选"
        if plan["buy_code"]
        else {
            "kill_switch": "账户停机",
            "full": "有仓不换仓",
            "unverified": "未核验，禁止新增",
        }.get(mode, "无新增")
    )
    status = "、".join("待卖 " + c for c in plan["sell_codes"]) or "、".join(
        ctx["kill_switch"].get("alerts", [])
    )
    return [
        day,
        payload["market"],
        pick.get("name"),
        pick.get("code"),
        pick.get("type"),
        pick.get("pct"),
        pick.get("amt_yi"),
        pick.get("sector"),
        pick.get("sector_etf"),
        "、".join(pick.get("concepts", [])),
        pick.get("abort_open_above") if plan["buy_code"] else "",
        note,
        PROFILE,
        ctx["next_day"],
        "、".join(peer.get("roles", [])),
        f"{lock['wave']} / {lock['confirmed']}" if lock else "",
        ("同群强优先" if peer.get("strong") else "普通") if pick else "",
        status,
        payload["params"]["sha256"],
    ]


def fmt_stock(row):
    """漏斗展示：名称(代码)·板块；缺字段时退回代码。"""
    code = str(row.get("code") or "")
    name = str(row.get("name") or "")
    sector = str(row.get("sector") or "")
    label = f"{name}({code})" if name else code
    text = f"{label}·{sector}" if sector else label
    reason = str(row.get("reason") or "")
    return f"{text}（{reason}）" if reason else text


FUNNEL_LEVEL = {
    "S1": "选股池",
    "S1R": "选股池",
    "S3板块": "板块层",
    "S24": "板块层",
    "S3概念": "板块层",
    "R1": "板块层",
    "S19": "个股层",
    "S20": "个股层",
    "S22": "个股层",
    "S26": "个股层",
}
FUNNEL_ORDER = {"选股池": 0, "大盘层": 1, "板块层": 2, "个股层": 3}


def funnel_rows(payload, funnel):
    if (
        digest(funnel) != payload["funnel_sha256"]
        or funnel["date"] != payload["date"]
        or not funnel["check"]["ok"]
    ):
        raise ValueError("漏斗与正式计划不一致")
    day = payload["date"]
    rows = []
    for st in funnel["stages"]:
        detail = (
            "、".join(fmt_stock(c) for c in st["codes"])
            if st["cut"] <= 9
            else f"{st['cut']} 只"
        )
        level = FUNNEL_LEVEL.get(str(st["stage"]), "个股层")
        rows.append(
            [day, level, f"{st['stage']} {st['label']}", st["remain"], detail, PROFILE]
        )
    gate_rows = [
        [
            day,
            "大盘层",
            g["label"],
            f"实际 {g['actual']}",
            "通过" if g["passed"] else "未通过",
            PROFILE,
        ]
        for g in funnel["gates"]
    ]
    if funnel["mode"] == "gate_blocked":
        gate_rows.append(
            [day, "大盘层", "市场门未过", funnel["unevaluated"], "", PROFILE]
        )
    rows = gate_rows + rows
    rows.append(
        [
            day,
            "个股层",
            "最终候选 仅候选，拟买须另查开盘计划",
            payload["n_candidates"],
            "、".join(fmt_stock(r) for r in payload["candidates"]),
            PROFILE,
        ]
    )
    rows.sort(key=lambda r: FUNNEL_ORDER.get(str(r[1]), 9))
    return rows


def load_annotations():
    """当前静态行业映射与核心票库标签，仅作展示解释，不参与建群。"""
    try:
        industries = read(INDUSTRY_MAP)
    except (OSError, ValueError, EOFError):
        industries = {}
    core = {}
    if CORE_LIBRARY.is_file():
        with CORE_LIBRARY.open(encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                code = str(row.get("代码") or "")
                theme = str(row.get("概念/板块") or "")
                role = str(row.get("角色") or "")
                if code and theme:
                    core.setdefault(code, []).append(f"{theme}·{role}" if role else theme)
    return industries, core


def wave_annotations(members, industries, core):
    ind, theme = {}, {}
    for code in members:
        name = industries.get(code)
        if name:
            ind[name] = ind.get(name, 0) + 1
        for label in core.get(code, []):
            topic = label.split("·", 1)[0]
            theme[topic] = theme.get(topic, 0) + 1
    ind_text = "、".join(
        f"{k}({v})" for k, v in sorted(ind.items(), key=lambda x: -x[1])[:3]
    )
    theme_text = "、".join(
        f"{k}({v})"
        for k, v in sorted(theme.items(), key=lambda x: -x[1])[:3]
        if v >= 2
    )
    return ind_text, theme_text


def role_rows(waves, day):
    """最近确认行情中，有角色的成员与锚点；一成员一行。"""
    master = v7_universe.load_master(min(day, datetime.now(SH).strftime("%Y%m%d")))
    industries, core = load_annotations()
    rows = []
    for w in sorted(waves, key=lambda x: x["confirmed"], reverse=True)[:ROLE_WAVES]:
        members = w.get("members") or {}
        anchor = w.get("anchor")
        for code, mask in members.items():
            if not mask and code != anchor:
                continue
            names = [name for i, name in enumerate(rule.NAMES) if int(mask) & (1 << i)]
            rows.append([
                day,
                w.get("wave"),
                w.get("start"),
                w.get("confirmed"),
                len(members),
                code,
                v7_universe.stock_name(master, code, day),
                "、".join(names) if names else "成员",
                "锚点" if code == anchor else "",
                round(float(w.get("move") or 0) * 100, 2),
                industries.get(code) or "",
                "、".join(core.get(code, [])[:3]),
            ])
    return [ROLE_COLUMNS] + rows


def role_history_rows(waves, day):
    """全部确认情节：一行一段，列出各角色成员。"""
    master = v7_universe.load_master(min(day, datetime.now(SH).strftime("%Y%m%d")))
    industries, core = load_annotations()

    def stock(code):
        return f"{v7_universe.stock_name(master, code, day)}({code})"

    rows = []
    for w in sorted(waves, key=lambda x: (x["confirmed"], x["wave"]), reverse=True):
        if str(w.get("confirmed") or "") < "20220104":
            continue
        members = w.get("members") or {}
        anchor = w.get("anchor")
        buckets = [[] for _ in rule.NAMES]
        for code, mask in members.items():
            for i in range(len(rule.NAMES)):
                if int(mask) & (1 << i):
                    buckets[i].append(stock(code))
        ind_text, theme_text = wave_annotations(members, industries, core)
        rows.append(
            [
                w.get("wave"),
                w.get("start"),
                w.get("confirmed"),
                len(members),
                round(float(w.get("move") or 0) * 100, 2),
                stock(anchor) if anchor else "",
                *["、".join(x) for x in buckets],
                ind_text,
                theme_text,
            ]
        )
    return [ROLE_HISTORY_COLUMNS] + rows


def write_extra(wb, name, rows):
    wb.ensure_tab(name)
    wb.ensure_extra_capacity(name, len(rows) + 10)
    try:
        old = wb.get(name)
    except ValueError:
        old = []
    if len(rows) > 500:
        wb.put_chunked(name, old, rows)
    else:
        wb.put(name, old, rows, check_first=bool(old))


def sync_role(payload=None, book=None, day=None):
    """角色库与角色历史：生产取当日归档；验收可传 live Book。"""
    recent = history = None
    if payload is not None:
        rb = (payload.get("context") or {}).get("role_book") or {}
        path = ROOT / str(rb.get("file") or "")
        if not rb or not path.is_file():
            return
        with gzip.open(path, "rt", encoding="utf8") as f:
            raw = json.load(f)
        day = payload["date"]
        recent = role_rows(raw.get("waves") or [], day)
        hist = (payload.get("context") or {}).get("role_history") or {}
        hpath = ROOT / str(hist.get("file") or "")
        if hist and hpath.is_file():
            with gzip.open(hpath, "rt", encoding="utf8") as f:
                hraw = json.load(f)
            history = role_history_rows(hraw.get("waves") or [], day)
    elif book is not None and day:
        waves = [book.freeze(w) for w in book.waves]
        recent = role_rows(waves, day)
        history = role_history_rows(waves, day)
    else:
        return
    wb = Workbook()
    write_extra(wb, ROLE_TAB, recent)
    if history is not None:
        write_extra(wb, ROLE_HISTORY_TAB, history)


def position_rows(payload):
    ctx = payload["context"]
    rows = []
    for r in ctx["exit_decision"]["positions"]:
        sell = r["action"] == "sell"
        status = "待卖" if sell else "无报价" if r.get("close") is None else "持有"
        rows.append(
            [
                r["code"],
                r.get("name"),
                r["entry_date"],
                r["entry"],
                r.get("close"),
                r.get("shares"),
                r.get("trade_session"),
                ctx["kill_switch"]["level"],
                ctx["next_day"] if sell else "",
                status + " " + "、".join(r.get("reasons") or []),
                payload["date"],
                r["rule_profile"],
                r.get("exit_signal_date"),
                r.get("wave"),
                round(r["drawdown"] * 100, 3) if r.get("drawdown") is not None else "",
            ]
        )
    return rows or [
        [
            "登记空仓",
            "仅据成交流水及持仓视图",
            payload["date"],
            PROFILE,
            ctx["kill_switch"]["level"],
        ]
    ]


def actual_rows(root, day):
    """只列切换后已平仓真实登记。保留旧记录，不把纸面结果滚入实盘。"""
    fills = (root / "data/live/v7_fills.jsonl").read_text(encoding="utf-8")
    _, closed, errors = v7_ledger.replay_fills(
        [json.loads(line) for line in fills.splitlines() if line.strip()]
    )
    if errors:
        raise ValueError("流水异常，停止同步")
    days = sorted(read(root / "data/index/sse_daily.pkl"))
    rows = []
    for x in closed:
        if not rule.active(x["exit_date"]) or x["exit_date"] > day:
            continue
        i, j = days.index(x["entry_date"]), days.index(x["exit_date"])
        if not i:
            raise ValueError("成交缺信号日前一日")
        signal = days[i - 1]
        label = "原仓"
        if rule.active(signal):
            original = snapshot(signal, root)
            label = (
                PROFILE
                if original["context"]["entry_plan"]["buy_code"] == x["code"]
                else "计划外"
            )
        rows.append(
            [
                "已登记",
                x["entry_date"],
                x["exit_date"],
                x["code"],
                x["name"],
                "",
                x["entry"],
                x["exit"],
                round(x["ret_pct"], 5),
                round((x["cash_out"] / x["cash_in"] - 1) * 100, 5),
                j - i,
                x.get("reason") or "",
                "",
                label,
                signal,
                "",
                "",
                "登记成交原价，逐笔估费，不含未登记分红送转",
            ]
        )
    return rows[::-1]


def updated(name, old, payload, *, funnel=None, actual=None, cleaned=False):
    """同一收盘日重复投递不增行。只刷新当期漏斗和持仓区，保留分隔标记以下历史。"""
    day = payload["date"]
    headers = {
        SIGNALS: SIGNAL_COLUMNS,
        FUNNEL: FUNNEL_COLUMNS,
        POSITIONS: POSITION_COLUMNS,
        TRADES: TRADE_COLUMNS,
    }
    if old[0] != headers[name]:
        raise ValueError(f"{name} 的表头未通过迁移校验")
    if name == SIGNALS:
        if len(old) > 1 and str(old[1][0]) > day:
            raise ValueError("禁止旧日信号倒灌")
        return [old[0], signal_row(payload)] + [
            r for r in old[1:] if not r or str(r[0]) != day
        ]
    if name == TRADES:
        if actual is None:
            raise ValueError("缺成交核对")
        return (
            [old[0]]
            + actual
            + [r for r in old[1:] if not r or r[0] != "已登记" or len(r) < 18]
        )
    if name == FUNNEL:
        return [old[0]] + funnel_rows(payload, funnel)
    if name == POSITIONS and cleaned:
        return [old[0]] + position_rows(payload)
    cut = next((i for i, r in enumerate(old) if r and r[0] == HISTORY), None)
    if cut is None:
        raise ValueError(f"{name} 缺历史分隔，拒绝覆盖")
    rows = position_rows(payload) if name == POSITIONS else funnel_rows(payload, funnel)
    return [old[0]] + rows + old[cut:]


def sync(payload, *, label, status):
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(LOCK), timeout=3):
        wb = Workbook()
        wb.installed()
        if payload is None:
            log_result(label, status, "切换提醒，旧计划不执行。未生成交易信号。", wb=wb)
            return
        day = payload["date"]
        if digest(payload) != digest(snapshot(day)) or payload["context"][
            "account_sha256"
        ] != fingerprint(ROOT, datetime.now(SH).strftime("%Y%m%d")):
            raise ValueError("快照或持仓已变化，停止写表")
        current = wb.get(SIGNALS)
        # 晨间只核对并记日志。前晚同步中断时，按同一份正式快照补齐缺页。
        if (
            not label.startswith("09:00")
            or len(current) < 2
            or not equal(current[1:2], [signal_row(payload)])
        ):
            funnel = read_json(ROOT / "reports" / f"v7_funnel_{day}.json")
            actual = actual_rows(ROOT, day)
            for name in (TRADES, POSITIONS, FUNNEL, SIGNALS):
                old = wb.get(name) if name != SIGNALS else current
                new = updated(
                    name,
                    old,
                    payload,
                    funnel=funnel,
                    actual=actual,
                    cleaned=cleaned_path().is_file() and hasattr(wb, "book_id"),
                )
                wb.put(name, old, new)
        if hasattr(wb, "ensure_role_tab"):
            sync_role(payload=payload)
        note = f"{day} · {PROFILE} · 候选 {payload['n_candidates']} · {signal_row(payload)[11]}"
        log_result(label, status, note, wb=wb)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("command", choices=("preview", "install", "verify"))
    args = cli.parse_args()
    try:
        LOCK.parent.mkdir(parents=True, exist_ok=True)
        with FileLock(str(LOCK), timeout=3):
            wb = Workbook()
            report = (
                verify(wb)
                if args.command == "verify"
                else install(wb, preview=args.command == "preview")
            )
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        detail = (
            str(exc) if type(exc) in (ValueError, RuntimeError) else type(exc).__name__
        )
        if any(w in detail.lower() for w in ("token", "http", "secret", "bearer")):
            detail = type(exc).__name__
        print(f"P01 飞书迁移或核验中止（{detail[:130]}）", file=sys.stderr)
        return 5


if __name__ == "__main__":
    raise SystemExit(main())
