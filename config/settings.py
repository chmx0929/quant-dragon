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


DATA_PENDING_DATE: str | None = None
"""非 None 表示「今天已收盘但数据源尚未发布」，值为被跳过的日期（YYYYMMDD）。
报告层应展示该标志，让读者知道本次口径是 T-1 而非"今天没机会"。"""

_READY_CACHE: dict[str, tuple[float, bool]] = {}
_READY_TTL = 300          # 5 分钟：同一次运行内不重复探测，跨运行能感知出数


def _daily_ready(date: str, calendar_provider=None) -> bool:
    """探测某个交易日的日线是否已发布（用 `daily(trade_date=)` 返回行数判断）。

    ★ 为什么用数据探测而不是钟点阈值：各接口发布时刻差异大（日线 17–19 点、
      ths_daily 19–20 点、limit_list_d 更晚），任何硬编码钟点都会在某个区间出错。
      探测失败（网络/权限）按**未就绪**处理 —— 宁可退回 T-1，也不拿空数据出推荐。
    """
    import time as _t
    if not date:
        return False
    hit = _READY_CACHE.get(date)
    if hit and (_t.time() - hit[0]) < _READY_TTL:
        return hit[1]
    ok = False
    try:
        pro = calendar_provider if calendar_provider is not None else _pro_for_cal()
        if not hasattr(pro, "daily"):
            # 探测通道不可用（测试替身 / 只提供 trade_cal 的 provider）⇒ **沿用旧口径**：
            # 15:00 即视为已完成。生产路径的 pro 一定带 daily，不受影响。
            _READY_CACHE[date] = (_t.time(), True)
            return True
        df = pro.daily(trade_date=date)
        import pandas as _pd
        if not isinstance(df, _pd.DataFrame):
            # 非 DataFrame（测试替身 / Mock）⇒ 无法判定，**沿用旧口径**：
            # 不能因为"测不了"就回退，否则边界语义被探测逻辑改写。
            _READY_CACHE[date] = (_t.time(), True)
            return True
        ok = len(df) > 200                          # 正常全市场 5000+ 行；>200 即视为已发布
    except Exception:  # noqa: BLE001
        ok = False
    _READY_CACHE[date] = (_t.time(), ok)
    return ok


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
    # ★★ 2026-11-05 修 P0「时点幻觉」：
    #   原实现 15:00 一到就认为"今天已完成"，但 tushare 的日线要 17:00–19:00 才发布、
    #   ths_daily 19–20 点、limit_list_d 更晚。15:00–19:30 之间跑会得到：
    #     ① 当日行情为空 ⇒ 推荐数归零（"看起来今天没机会"）
    #     ② moment 判 closed ⇒ track_recommend 用不完整 K 线结算台账（写坏不可重建资产）
    #   ⇒ 15:00 之后**必须探测数据是否真的就绪**，未就绪就回退到 T-1 并在产物里标 pending。
    if (current.hour, current.minute) < (15, 0):
        completed -= timedelta(days=1)
    elif not _daily_ready(completed.strftime("%Y%m%d"), calendar_provider):
        # 数据未就绪：回退到前一自然日，随后的 calendar 查询会落到最近的已完成交易日
        completed -= timedelta(days=1)
        globals()["DATA_PENDING_DATE"] = current.strftime("%Y%m%d")
    end = min(as_of or completed.strftime("%Y%m%d"), completed.strftime("%Y%m%d"))
    start = (datetime.strptime(end, "%Y%m%d")
             - timedelta(days=lookback_days)).strftime("%Y%m%d")
    # ★ 2026-11-15：周末/节假日 15:00 后也会走到「探不到今日日线」这条分支
    #   （今天本来就没有行情）⇒ 曾把周日误登记成 DATA_PENDING_DATE，让计划书/推送/
    #   HTML 全挂上「今日日线尚未发布」的假横幅。这里回查「被探测的那天是否真开市」，
    #   不是交易日就撤掉 pending。
    _pending = str(globals().get("DATA_PENDING_DATE") or "")
    _query_end = max(end, _pending) if _pending else end
    try:
        pro = calendar_provider if calendar_provider is not None else _pro_for_cal()
        cal = pro.trade_cal(exchange="SSE", start_date=start, end_date=_query_end)
        opens = sorted(str(x) for x in cal[cal["is_open"] == 1]["cal_date"]
                       if start <= str(x) <= end)
        if _pending:
            try:
                _row = cal[cal["cal_date"].astype(str) == _pending]
                _is_open = int(str(_row.iloc[0]["is_open"]).strip()) if len(_row) else 1
            except Exception:  # noqa: BLE001
                _is_open = 1          # 判不出来就保守保留 pending（宁可多提示）
            if not _is_open:
                globals()["DATA_PENDING_DATE"] = None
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

def data_pending_note() -> str:
    """「今日日线未发布、本次口径回退到 T-1」的统一提示；无 pending 时返回空串。

    ★ 2026-11-14 补消费端：`DATA_PENDING_DATE` 此前**只写不读**（唯一读取点是自检），
      产物与报告看不出「这是 T-1，不是今天」。计划书 / 推送 / 题材结果统一调用本函数，
      避免各处自己拼文案导致口径漂移。
    """
    d = str(DATA_PENDING_DATE or "")
    if not d:
        return ""
    return (f"今日（{d}）日线尚未发布：本次口径为 T-1（不是今日）；"
            f"不要把「0 推荐」读成「今天没有机会」。")
