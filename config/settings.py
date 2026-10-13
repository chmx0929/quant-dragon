# -*- coding: utf-8 -*-
"""
quant-dragon 全局配置
=====================
A 股主板非 ST「龙头战法」系统 —— 独立于旧 sector_gantt / 决策台 pipeline。

目录约定
--------
data/news/          政策·快讯·公告消息落盘 (按天 jsonl)
data/limit_up/      涨停梯队每日快照 (按天 jsonl)
data/concepts/      题材/概念热力快照
data/daily/         个股日线缓存 (parquet/csv)
logs/               采集留痕
reports/            HTML 交付报告
"""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# ---------------- 路径 ----------------
DATA_DIR = ROOT / "data"
NEWS_DIR = DATA_DIR / "news"
LIMIT_UP_DIR = DATA_DIR / "limit_up"
CONCEPT_DIR = DATA_DIR / "concepts"
DAILY_DIR = DATA_DIR / "daily"
LOG_DIR = ROOT / "logs"
REPORT_DIR = ROOT / "reports"

for _d in (NEWS_DIR, LIMIT_UP_DIR, CONCEPT_DIR, DAILY_DIR, LOG_DIR, REPORT_DIR):
    _d.mkdir(parents=True, exist_ok=True)

# ---------------- 数据源凭证 ----------------
TUSHARE_TOKEN_FILE = Path(r"C:\Users\chmx0\.tushare_token")


def tushare_token() -> str:
    """Tushare Pro token：优先环境变量，其次本地文件。"""
    tok = os.environ.get("TUSHARE_TOKEN", "").strip()
    if tok:
        return tok
    if TUSHARE_TOKEN_FILE.exists():
        return TUSHARE_TOKEN_FILE.read_text(encoding="utf-8").strip()
    raise RuntimeError("未找到 Tushare token：请设置 TUSHARE_TOKEN 或写入 %s" % TUSHARE_TOKEN_FILE)


# ---------------- 股票池范围 ----------------
# 龙头战法核心池：主板（沪 60 / 深 00）+ 非 ST + 非科创创业北交所
MAIN_BOARD_PREFIX = ("600", "601", "603", "605", "000", "001", "002", "003")
EXCLUDE_PREFIX = ("300", "301", "688", "689", "8", "4", "9")
# 中军识别：流通市值门槛（亿元）
ZHONGJUN_FLOAT_MV_MIN = 200.0
# 中军识别：单日成交额门槛（亿元）
ZHONGJUN_AMOUNT_MIN = 10.0

# ---------------- 消息落盘 ----------------
NEWS_CATEGORIES = ("policy", "flash", "announcement", "hot", "research")
# 情感方向
SENTIMENTS = ("positive", "negative", "neutral")

# ---------------- 均线组 ----------------
MA_WINDOWS = (5, 10, 20, 60)


# ---------------- 最新交易日解析（★ 唯一的实现，禁止各脚本各写一份） ----------------
# 为什么必须有这个函数
# -------------------
# 此前 `build_playbook` / `theme_pick` / `low_absorb` 三个脚本各自写死
# `--date` 默认值（20260930 / 20260929 / 20260929），而且**互相不一致**。
# 后果：次日直接跑默认值会静默拿到**上一个交易日**的数据，
# 报告照样生成、数字照样自洽、没有任何提示 —— 属于陷阱 130/139 家族
# （"能跑通" ≠ "用的是最新数据"）。
# 现在三个脚本共用 `resolve_trade_date()`，默认值 = 数据里真实存在的最近交易日。
def _pro_for_cal():
    """取一个 tushare pro（延迟导入，避免 settings 被 import 时就联网）。"""
    from datahub.rate_limit import get_pro
    return get_pro()


def latest_trade_date(as_of: str | None = None, lookback_days: int = 40,
                      *, now=None, calendar_provider=None) -> str | None:
    """最近一个**已完成**的交易日的 YYYYMMDD。

    as_of        不传则用系统今天；传 YYYYMMDD 则视为"这一天（含）之前"
    lookback_days 向前回溯的日历天数（覆盖长假）
    取不到交易日历时返回 None（调用方必须显式处理，不许兜底成今天）。
    """
    from datetime import datetime, timedelta, timezone

    # 显式历史 as_of 含该日；今天或未来的上界仍不得越过已完成的收盘。
    # 固定 UTC+8 避免宿主时区/Windows tzdata 影响交易日解析。
    shanghai = timezone(timedelta(hours=8))
    current = now or datetime.now(shanghai)
    current = (current.replace(tzinfo=shanghai) if current.tzinfo is None
               else current.astimezone(shanghai))
    completed = current.date()
    if (current.hour, current.minute) < (15, 0):
        completed -= timedelta(days=1)
    end = min(as_of or completed.strftime("%Y%m%d"), completed.strftime("%Y%m%d"))
    start = (datetime.strptime(end, "%Y%m%d")
             - timedelta(days=lookback_days)).strftime("%Y%m%d")
    try:
        pro = calendar_provider if calendar_provider is not None else _pro_for_cal()
        cal = pro.trade_cal(exchange="SSE", start_date=start, end_date=end)
        opens = sorted(str(x) for x in cal[cal["is_open"] == 1]["cal_date"]
                       if start <= str(x) <= end)
        return opens[-1] if opens else None
    except Exception:  # noqa: BLE001
        return None


def resolve_trade_date(user_value: str | None, as_of: str | None = None) -> tuple[str, str]:
    """把 CLI 的 `--date` 解析成 (日期, 来源说明)。

    - 用户显式给了日期 → 原样返回，来源 = "用户指定"
    - 没给 → 用 `latest_trade_date()`，来源 = "自动=最近已完成交易日"
    - 交易日历不可用 → 抛 RuntimeError（fail-closed，绝不静默用旧日期）
    """
    if user_value:
        return str(user_value), "用户指定"
    d = latest_trade_date(as_of)
    if not d:
        raise RuntimeError(
            "无法解析最近交易日（交易日历不可用）。请显式传 --date YYYYMMDD，"
            "不要依赖默认值 —— 静默用旧日期会让报告数字看起来自洽但实际过期。")
    return d, "自动=最近已完成交易日"
