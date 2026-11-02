# -*- coding: utf-8 -*-
"""适配层基类与统一数据结构。"""
from __future__ import annotations

import time
from dataclasses import dataclass, field, asdict
from datetime import datetime
from typing import Any


@dataclass
class ChannelStatus:
    """单个通道的体检结果。"""
    channel: str                 # 通道名，如 "tushare"
    capability: str              # 能力名，如 "policy_news"
    ok: bool                     # 是否可用
    latency_ms: int = 0          # 往返耗时
    sample_count: int = 0        # 样例条数
    error: str = ""              # 失败原因
    note: str = ""               # 备注（数据口径、权限限制等）
    checked_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))

    def to_dict(self) -> dict:
        """转成纯 dict（`asdict` 深拷贝），用于 JSON 落盘与报告渲染。"""
        return asdict(self)


@dataclass
class Record:
    """统一消息/数据记录结构 —— 落盘与去重的唯一货币。"""
    title: str
    content: str = ""
    publish_ts: str = ""         # 归一化 "YYYY-MM-DD HH:MM:SS"
    source: str = ""             # 通道名
    media: str = ""              # 媒体名，如 "财联社"
    url: str = ""
    category: str = "flash"      # policy / flash / announcement / hot / research
    sentiment: str = "neutral"   # positive / negative / neutral
    sentiment_score: float = 0.0
    raw_id: str = ""             # 源侧 id，用于优先去重
    tags: list[str] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict:
        """转成纯 dict（`asdict` 深拷贝）—— 落盘/去重/统计都吃这个结构。"""
        return asdict(self)


class BaseAdapter:
    """所有通道适配器的基类。

    子类需实现：
      - name          通道名
      - probe()       体检，返回 ChannelStatus 列表
      - fetch_policy_news() / fetch_flash_news() / ...  按需实现
    """

    name: str = "base"

    # ---------------- 体检 ----------------
    def probe(self) -> list[ChannelStatus]:
        """体检本通道，每个「通道 × 能力」返回一条 `ChannelStatus`（子类必须实现）。

        ★ 判「可用」不能只看返回 ok：必须带**样例条数**（sample_count > 0）。
          MCP 侧存在「授权正常、ok:true，但业务返回 200103/空表」的情况（README 纪律 7）。
        """
        raise NotImplementedError

    # ---------------- 能力接口（有则实现） ----------------
    def fetch_policy_news(self, **kw) -> list[Record]:
        """政策/宏观新闻（可判利好利空）。"""
        return []

    def fetch_flash_news(self, **kw) -> list[Record]:
        """实时快讯。"""
        return []

    def fetch_announcements(self, **kw) -> list[Record]:
        """上市公司公告。"""
        return []

    def fetch_hot_rank(self, **kw) -> list[Record]:
        """热点/人气榜资讯。"""
        return []

    # ---------------- 工具 ----------------
    @staticmethod
    def _timed(fn, *a, **kw):
        """执行并返回 (结果, 耗时毫秒)。"""
        t0 = time.perf_counter()
        out = fn(*a, **kw)
        return out, int((time.perf_counter() - t0) * 1000)

    @staticmethod
    def classify_sentiment(text: str) -> str:
        """基于关键词典的粗粒度情感方向判定。

        注意：这是**兜底**逻辑。若通道本身带情感标签（如 caihui 的
        company_sentiment、ifind 的 sensitive 参数），优先使用通道标签。
        """
        if not text:
            return "neutral"
        pos = ("利好", "上涨", "增长", "超预期", "提振", "受益", "突破", "中标",
               "涨停", "获批", "获批", "签约", "扩产", "回购", "增持", "降息",
               "降准", "补贴", "贴息", "减税", "支持", "鼓励", "放松", "回暖",
               "回升", "新高", "扭亏", "预增", "落地", "推进", "加快")
        neg = ("利空", "下跌", "下滑", "亏损", "不及预期", "减持", "质押", "违约",
               "退市", "处罚", "立案", "警示函", "问询", "监管函", "冻结", "逾期",
               "停产", "事故", "破产", "爆雷", "退潮", "跌停", "回落", "承压",
               "裁员", "中止", "终止", "失败", "减速", "萎缩", "下调")
        p = sum(1 for w in pos if w in text)
        n = sum(1 for w in neg if w in text)
        if p > n:
            return "positive"
        if n > p:
            return "negative"
        return "neutral"
