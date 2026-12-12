"""受限的日线规则。条件只允许已知指标、比较运算符和数值，不执行表达式。"""

from datetime import datetime
from functools import lru_cache
from math import isfinite
import operator
import re

from config.v7 import is_excluded_code, research_allowed

OPS = {">": operator.gt, ">=": operator.ge, "<": operator.lt, "<=": operator.le}
FIELDS = {"pct", "close", "amount_yi", "close_range_pct"}
POSITION = {"pnl_pct", "drawdown_pct"}
WINDOW = re.compile(r"(ma_gap_pct|return_pct|breakout_pct|amount_ratio)_([1-9][0-9]{0,2})")
KEYS = {"id", "hypothesis", "start", "end", "split", "codes", "signals", "entry_all",
        "rank", "exit_any", "hold_days", "capital", "max_gap_pct"}


def price(x):
    return type(x) in (int, float) and isfinite(x) and x > 0


@lru_cache(maxsize=256)
def parse_field(field):
    if field in FIELDS or field in POSITION:
        return field, 0
    match = WINDOW.fullmatch(field)
    if not match or int(match[2]) > 250:
        raise ValueError(f"未知指标或窗口不在 1 至 250 之间，收到 {field}")
    return match[1], int(match[2])


def date(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{8}", value):
        raise ValueError("日期必须是 YYYYMMDD 字符串")
    datetime.strptime(value, "%Y%m%d")
    return value


def code(value):
    if not isinstance(value, str) or is_excluded_code(value):
        raise ValueError(f"请使用沪深主板全码，收到 {value}")
    return value


def validate(spec):
    """拒绝未知参数，避免拼写错误让条件静默失效。返回所需预热交易日数。"""
    if not isinstance(spec, dict) or set(spec) - KEYS:
        raise ValueError("方案必须是 JSON 对象，且只包含文档列出的字段")
    if not re.fullmatch("[A-Za-z0-9][A-Za-z0-9_-]{0,47}", str(spec.get("id") or "")):
        raise ValueError("id 请用英文字母、数字、下划线或短横线")
    if not isinstance(spec["id"], str) or not isinstance(spec.get("hypothesis"), str) or not spec["hypothesis"].strip():
        raise ValueError("请填写字符串 id 和 hypothesis")
    start, end = date(spec.get("start")), date(spec.get("end"))
    if start > end or not research_allowed(end, "tuning")[0]:
        raise ValueError("起止日期颠倒或进入封存期")
    if "split" in spec and not start < date(spec["split"]) <= end:
        raise ValueError("分界日须晚于开始日且在区间内")
    hold = spec.get("hold_days")
    if type(hold) is not int or hold < 1:
        raise ValueError("hold_days 必须为正整数")
    if not price(spec.get("capital", 40000)) or not price(spec.get("max_gap_pct", 1)):
        raise ValueError("capital 与 max_gap_pct 必须为正数")
    if ("signals" in spec) == ("codes" in spec):
        raise ValueError("signals 和 codes 必须且只能选择其一")
    if "signals" in spec:
        if not isinstance(spec["signals"], list) or not spec["signals"] or "rank" in spec:
            raise ValueError("手选模式须提供非空 signals，同日以列表顺序优先，不能配置 rank")
        seen = set()
        for s in spec["signals"]:
            if not isinstance(s, dict) or set(s) - {"code", "date", "exit_date"}:
                raise ValueError("每个信号只支持 date、code、exit_date")
            d, c = date(s.get("date")), code(s.get("code"))
            if not start <= d <= end or (d, c) in seen:
                raise ValueError(f"信号重复或越界 {d} {c}")
            seen.add((d, c))
            if "exit_date" in s and not d < date(s["exit_date"]) <= end:
                raise ValueError("手动卖出信号必须在买入信号之后且在回测区间内")
    else:
        codes = spec["codes"]
        if codes != "all":
            if not isinstance(codes, list) or not codes or len({code(c) for c in codes}) != len(codes):
                raise ValueError("codes 应为 all 或不重复的非空全码列表")
        if not spec.get("entry_all"):
            raise ValueError("筛选模式须提供至少一条 entry_all 条件")

    fields = set()
    rank = spec.get("rank", ["amount_yi", "desc"])
    if not isinstance(rank, list) or len(rank) != 2 or rank[1] not in ("asc", "desc"):
        raise ValueError("rank 格式为 [指标名, asc 或 desc]")
    if not isinstance(rank[0], str) or rank[0] in POSITION:
        raise ValueError("排序须用行情指标")
    fields.add(rank[0])
    for kind in ("entry_all", "exit_any"):
        if not isinstance(spec.get(kind, []), list):
            raise ValueError(f"{kind} 应为条件列表")
        for rule in spec.get(kind, []):
            if not isinstance(rule, list) or len(rule) != 3:
                raise ValueError(f"{kind} 的每条条件须为 [指标, 比较符, 阈值]")
            field, op, threshold = rule
            if (not isinstance(field, str) or not isinstance(op, str) or op not in OPS
                    or type(threshold) not in (int, float) or not isfinite(threshold)
                    or kind == "entry_all" and field in POSITION):
                raise ValueError(f"无效条件 {rule}")
            fields.add(field)
    return max(parse_field(f)[1] for f in fields)


def metric(field, market, i, c, position=None):
    """收盘后计算。窗口只读 i-N 至 i-1，复权比较使用日期各自的因子。"""
    kind, n = parse_field(field)
    d = market.days[i]
    q = market.raw[d].get(c, {})
    close, amount = q.get("close"), q.get("amount")
    if kind == "amount_yi":
        return amount / 1e5 if price(amount) else None
    if not price(close):
        return None
    if kind == "close":
        return close
    if kind == "pct":
        ref = q.get("pre_close")
        return (close / ref - 1) * 100 if price(ref) else None
    if kind == "close_range_pct":
        h, low = q.get("high"), q.get("low")
        if price(h) and price(low) and h > low and low <= close <= h:
            return 100 * (close - low) / (h - low)
        return None
    if kind in POSITION:
        if not position:
            return None
        base = position["entry_adj" if kind == "pnl_pct" else "peak_adj"]
        mark = market.adjusted(d, c, close)
        return (mark / base - 1) * 100 if mark else None
    if i < n:
        return None
    history = market.days[i-n:i]
    if kind == "amount_ratio":
        amounts = [market.raw[t].get(c, {}).get("amount") for t in history]
        return amount * n / sum(amounts) if price(amount) and all(map(price, amounts)) else None
    key = "high" if kind == "breakout_pct" else "close"
    prev = [market.adjusted(t, c, market.raw[t].get(c, {}).get(key)) for t in history]
    mark = market.adjusted(d, c, close)
    if not mark or not all(prev):
        return None
    ref = {"ma_gap_pct": sum(prev) / n, "return_pct": prev[0], "breakout_pct": max(prev)}[kind]
    return 100 * (mark / ref - 1)
