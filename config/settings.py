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
