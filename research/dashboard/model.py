"""统一日期、收益单位与证据路径。账户曲线和事件研究各自核对，绝不把事件连乘。"""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from datetime import date, datetime
from functools import lru_cache
import hashlib
import json
import math
from pathlib import Path
import pickle
from statistics import fmean, median

from engine.v7_universe import stock_name

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "artifacts/backtests"
THROUGH = "20261231"
GROUPS = {
    "p01": "P01 及其对照",
    "core": "概念角色 · 日线",
    "theme": "概念角色 · 盘中",
    "hmq": "回马枪 H01",
    "blog": "博主推荐",
    "discovery": "Codex 自主策略",
    "archive": "历史专题",
}
# 交易行采用定长字段，避免向页面倾倒原报告或采集的原文。
COLUMNS = [
    "code",
    "name",
    "entry",
    "exit",
    "ret",
    "group",
    "signal",
    "reason",
    "buy",
    "sell",
    "info",
    "mark",
    "time",
    "sold",
]
MODES = {"nav": "收盘净值", "settled": "平仓净值", "event": "事件研究"}
SSE = "data/index/sse_daily.pkl"
MASTER = "data/alt/v7_security_master.pkl"


def as_path(path):
    path = (ROOT / path).resolve()
    path.relative_to(ROOT)
    return path


def rel(path):
    return as_path(path).relative_to(ROOT).as_posix()


def load_json(path):
    return json.loads(as_path(path).read_text("utf-8-sig"))


def read_csv(path):
    with as_path(path).open(encoding="utf-8-sig", newline="") as fd:
        return list(csv.DictReader(fd))


def local_cache(path):
    """只读预设的项目本地缓存。绝不从报告中的 cache 路径反序列化。"""
    path = as_path(path)
    path.relative_to(ROOT / "data")
    with path.open("rb") as fd:
        return pickle.load(fd)


@lru_cache(maxsize=2048)
def day(value: str):
    parsed = datetime.strptime(value, "%Y%m%d").date()
    if len(value) != 8 or value > THROUGH or parsed < date(1990, 1, 1):
        raise ValueError(f"日期超出研究范围 {value}")
    return value


def number(value):
    if value is None or value == "":
        return None
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"非有限数 {value}")
    return result


def close(actual, expected, label="数据", tol=0.0001):
    if actual is None and expected in (None, ""):
        return
    if (
        actual is None
        or expected in (None, "")
        or not math.isclose(float(actual), float(expected), abs_tol=tol, rel_tol=1e-10)
    ):
        raise ValueError(f"{label} 与原报告不符 ({actual} / {expected})")


def drawdown(nav):
    peak, dd = 1.0, 0.0
    for x in nav:
        if not math.isfinite(x) or x <= 0:
            raise ValueError(f"无效净值 {x}")
        peak = max(peak, x)
        dd = max(dd, (1 - x / peak) * 100)
    return dd


def stats(rows, nav):
    returns = [t[4] for t in rows if t[3]]
    return {
        "n": len(returns),
        "open": len(rows) - len(returns),
        "win": 100 * sum(x > 0 for x in returns) / len(returns) if returns else None,
        "mean": fmean(returns) if returns else None,
        "median": median(returns) if returns else None,
        "total": (nav[-1] - 1) * 100 if nav else None,
        "dd": drawdown(nav) if nav else None,
    }


def trade(
    code,
    entry,
    exit_,
    ret,
    group="",
    signal="",
    reason="",
    buy=None,
    sell=None,
    info="",
    mark=None,
    time="",
    sold="",
    name="",
):
    """ret 为百分数。未结浮盈只写 mark，避免误入胜率。"""
    entry, exit_ = day(entry), day(exit_) if exit_ else ""
    if (exit_ and exit_ <= entry) or (signal and day(signal) > entry):
        raise ValueError(f"交易时序异常 {code} {signal} {entry} {exit_}")
    r = number(ret)
    if bool(exit_) != (r is not None):
        raise ValueError(f"收益与平仓状态冲突 {code} {entry}")
    return [
        str(code),
        name or "",
        entry,
        exit_,
        r,
        group or "",
        signal or "",
        reason or "",
        number(buy),
        number(sell),
        info,
        number(mark),
        time or "",
        sold or "",
    ]


def digest(path):
    with as_path(path).open("rb") as fd:
        return hashlib.file_digest(fd, "sha256").hexdigest()


@dataclass
class Book:
    """看板所用的白名单数据。保留每张表、每个方案与原文件的对应关系。"""

    profiles: list = field(default_factory=list)
    tables: list = field(default_factory=list)
    catalog: list = field(default_factory=list)
    issues: list = field(default_factory=list)
    evidence: set = field(default_factory=set)
    sse: dict = field(default_factory=dict)
    master: dict = field(default_factory=dict)
    days: list = field(default_factory=list)

    def init_market(self):
        self.master = local_cache(MASTER)
        quotes = local_cache(SSE)
        self.sse = {
            day(d): float(quotes[d]["close"]) for d in sorted(quotes) if d <= THROUGH
        }
        self.days = list(self.sse)
        self.evidence.update([SSE, MASTER])

    def dates(self, start, end):
        return [d for d in self.days if start <= d <= end]

    def links(self, paths):
        files = []
        for path in paths:
            if not path:
                continue
            key = rel(path)
            if not (ROOT / key).is_file():
                raise FileNotFoundError(key)
            if key not in files:
                files.append(key)
            self.evidence.add(key)
        return files

    def profile(
        self,
        id,
        group,
        title,
        *,
        mode="nav",
        family="",
        status="探索",
        cost,
        rules,
        note,
        files,
        rows,
        dates=(),
        nav=(),
        sample=(),
        expected=None,
        tol=0.0001,
        **extra,
    ):
        if (
            group not in GROUPS
            or mode not in MODES
            or any(x["id"] == id for x in self.profiles)
        ):
            raise ValueError(f"方案注册冲突 {id}")
        dates = [day(d) for d in dates]
        nav = [float(v) for v in nav]
        if mode == "event":
            if dates or nav:
                raise ValueError("事件不能生成资金曲线")
            start, end = map(day, sample)
        else:
            if not dates or len(nav) != len(dates) or dates != sorted(set(dates)):
                raise ValueError(f"{id} 净值日期或长度有误")
            start, end = dates[0], dates[-1]
            if mode == "nav" and self.days and self.dates(start, end) != dates:
                raise ValueError(f"{id} 收盘净值缺交易日")
        if start > end:
            raise ValueError(id)
        if "realized" in extra:
            if mode != "nav" or len(extra["realized"]) != len(dates):
                raise ValueError(f"{id} 平仓点与盯市日期不匹配")
            drawdown(extra["realized"])
        allowed = set(self.dates(start, end)) if self.days else None
        if allowed is not None and (
            not allowed or any(d not in allowed for d in dates)
        ):
            raise ValueError(f"{id} 交易日历无覆盖")
        if any(len(t) != len(COLUMNS) for t in rows):
            raise ValueError(f"{id} 明细字段不完整")
        rows = sorted(rows, key=lambda t: (t[2], t[12], t[0]))
        for t in rows:
            if t[2] < start or (t[3] or t[2]) > end:
                raise ValueError(f"{id} 明细超出研究窗口 {t[:4]}")
            if allowed is not None and (
                t[2] not in allowed or (t[3] and t[3] not in allowed)
            ):
                raise ValueError(f"{id} 买卖日不在交易日历 {t[:4]}")
            if not t[1] and self.master and t[0] in self.master["stocks"]:
                t[1] = stock_name(self.master, t[0], t[2]) or ""
        metrics = stats(rows, nav)
        for k, v in (expected or {}).items():
            close(metrics[k], v, f"{id} {k}", tol)
        rec = dict(
            id=id,
            group=group,
            title=title,
            mode=mode,
            family=family,
            status=status,
            cost=cost,
            rules=rules,
            note=note,
            files=self.links(files),
            start=start,
            end=end,
            metrics=metrics,
            dates=dates,
            nav=nav,
            rows=rows,
            **extra,
        )
        self.profiles.append(rec)
        return rec

    def table(self, id, group, title, columns, rows, note, files=(), **extra):
        if any(x["id"] == id for x in self.tables) or not columns or not rows:
            raise ValueError(f"表为空或标识重复 {id}")
        if not all(len(r) == len(columns) for r in rows):
            raise ValueError(f"表格列数不一致 {id}")
        self.tables.append(
            dict(
                id=id,
                group=group,
                title=title,
                columns=columns,
                rows=rows,
                note=note,
                files=self.links(files),
                **extra,
            )
        )

    def reference(self, group, label, title, path, desc="", *, source=""):
        self.catalog.append(
            [group, label, title, rel(path), desc, rel(source) if source else ""]
        )
