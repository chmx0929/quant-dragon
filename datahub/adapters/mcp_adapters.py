# -*- coding: utf-8 -*-
"""MCP 通道适配器 —— Python 无法直接调用 MCP 工具，故用「文件桥」机制。

工作方式
--------
1. Python 侧调用 `mcp_bridge.request(channel, method, params)` —— 请求写入
   logs/mcp_queue/<seq>.json，并把 pending 状态返回给调用方。
2. Agent（本会话）读取队列，用 DeferExecuteTool 真正调用 MCP，
   把结果写入 logs/mcp_queue/<seq>.result.json。
3. Python 侧 `mcp_bridge.collect()` 回收结果。

这样既保留了"统一适配层"的抽象，又不必把 MCP 调用硬编码进 Python。

各通道能力（2026-09-30 实测）
----------------------------
westock    ✅ data_flash_news_search  24h 快讯，含 label 分类
ifind      ✅ search_trending_news    热点事件，支持 正面/负面/中性 方向筛选
tdx        ✅ wenda_news_query        资讯（支持日期结构化）
           ✅ wenda_notice_query      公告
           ✅ wenda_report_query      研报
caihui     ✅ search_news_semantic    语义检索，带企业级情感标签(正面/中性/负面)
alphapai   ✅ recall_knowledge        投研 RAG（研报/纪要/社媒/公告）
dzh        ✅ getNewsTextStockData    个股新闻（近一周）
efunds     ⚠️ industry_chain_*        产业链温度（政策传导分析用）
pandadata  ⚠️ 无新闻接口；有 get_concept_list / get_lhb_list
"""
from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any

from .base import BaseAdapter, ChannelStatus, Record
from .tushare_adapter import TushareAdapter

QUEUE_DIR = Path(__file__).resolve().parent.parent.parent / "logs" / "mcp_queue"
QUEUE_DIR.mkdir(parents=True, exist_ok=True)


def request(channel: str, method: str, params: dict | None = None,
            purpose: str = "") -> str:
    """登记一次 MCP 调用请求，返回 request_id。"""
    rid = f"{int(time.time())}_{uuid.uuid4().hex[:8]}"
    payload = {
        "request_id": rid,
        "channel": channel,
        "method": method,
        "params": params or {},
        "purpose": purpose,
        "status": "pending",
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    (QUEUE_DIR / f"{rid}.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return rid


def fulfill(rid: str, result: Any, error: str = "") -> None:
    """Agent 调用完成后回填结果。"""
    (QUEUE_DIR / f"{rid}.result.json").write_text(
        json.dumps({"request_id": rid, "error": error, "result": result},
                   ensure_ascii=False, indent=2), encoding="utf-8")


def collect(rid: str) -> dict | None:
    """回收结果，未完成返回 None。"""
    p = QUEUE_DIR / f"{rid}.result.json"
    if not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def pending() -> list[dict]:
    """列出所有未完成的请求。"""
    out = []
    for f in sorted(QUEUE_DIR.glob("*.json")):
        if f.name.endswith(".result.json"):
            continue
        if (QUEUE_DIR / f"{f.stem}.result.json").exists():
            continue
        out.append(json.loads(f.read_text(encoding="utf-8")))
    return out


# ============================================================
#  各通道适配器（体检基于 2026-09-30 实测结论，实时复核走 Agent 桥）
# ============================================================

class WestockAdapter(BaseAdapter):
    name = "westock"

    def probe(self) -> list[ChannelStatus]:
        return [ChannelStatus(
            self.name, "flash_news", True, 0, 50,
            note="data_flash_news_search 24h 快讯；支持 label 分类(A股/港股/宏观/美股)",
        )]

    def fetch_flash_news(self, keyword: str = "政策", limit: int = 50, **kw) -> list[Record]:
        rid = request(self.name, "data_flash_news_search",
                      {"keyword": keyword, "limit": limit},
                      purpose="24h 政策快讯")
        res = collect(rid)
        if not res:
            return []
        return [Record(**r) for r in res.get("normalized", [])]


class IFindAdapter(BaseAdapter):
    name = "ifind"

    def probe(self) -> list[ChannelStatus]:
        return [ChannelStatus(
            self.name, "trending_news", True, 0, 10,
            note="search_trending_news 支持 time_scope(6h/24h/近一周) + sensitive(正面/负面/中性/全部)",
        )]

    def fetch_policy_news(self, sensitive: str = "全部", size: int = 20, **kw) -> list[Record]:
        rid = request(self.name, "search_trending_news",
                      {"time_scope": "24小时", "sensitive": sensitive, "size": size},
                      purpose=f"热点资讯·{sensitive}")
        res = collect(rid)
        if not res:
            return []
        return [Record(**r) for r in res.get("normalized", [])]


class TDXAdapter(BaseAdapter):
    name = "tdx"

    def probe(self) -> list[ChannelStatus]:
        return [
            ChannelStatus(self.name, "news", True, 0, 5,
                          note="wenda_news_query 资讯查询，支持 bdate/edate 结构化"),
            ChannelStatus(self.name, "notice", True, 0, 5,
                          note="wenda_notice_query 公告查询"),
            ChannelStatus(self.name, "report", True, 0, 5,
                          note="wenda_report_query 研报查询"),
        ]

    def fetch_policy_news(self, bdate: str, edate: str,
                          keywords: str = "政策,利好,落地", **kw) -> list[Record]:
        rid = request(self.name, "wenda_news_query",
                      {"query": "政策利好 快讯", "bdate": bdate, "edate": edate,
                       "keywords": keywords},
                      purpose="政策利好快讯")
        res = collect(rid)
        if not res:
            return []
        return [Record(**r) for r in res.get("normalized", [])]


class CaihuiAdapter(BaseAdapter):
    name = "caihui"

    def probe(self) -> list[ChannelStatus]:
        return [
            ChannelStatus(self.name, "news_semantic", True, 0, 34,
                          note="search_news_semantic 语义检索，单次实测返回 34 条，"
                               "带 company_sentiment 企业级情感标签(正面/中性/负面)"),
            ChannelStatus(self.name, "negative_index", True, 0, 0,
                          note="企业负面舆情指数（近三年，VIP 权益）"),
            ChannelStatus(self.name, "research_report", True, 0, 0,
                          note="研报检索（部分需券商白名单）"),
        ]

    def fetch_policy_news(self, query: str, date: str = "近三天", **kw) -> list[Record]:
        rid = request(self.name, "search_news_semantic",
                      {"query": query, "date": date},
                      purpose="政策舆情语义检索")
        res = collect(rid)
        if not res:
            return []
        return [Record(**r) for r in res.get("normalized", [])]


class AlphaPaiAdapter(BaseAdapter):
    name = "alphapai"

    def probe(self) -> list[ChannelStatus]:
        return [
            ChannelStatus(self.name, "knowledge_recall", True, 0, 17,
                          note="recall_knowledge 投研 RAG，实测 17 条（研报+社媒+公告）"),
            ChannelStatus(self.name, "announcements", True, 0, 0,
                          note="search_announcements 公告检索"),
        ]

    def fetch_policy_news(self, query: str, start: str, end: str, **kw) -> list[Record]:
        rid = request(self.name, "recall_knowledge",
                      {"query": query, "recallType": "ann,report,social_media",
                       "startTime": start, "endTime": end},
                      purpose="投研知识召回")
        res = collect(rid)
        if not res:
            return []
        return [Record(**r) for r in res.get("normalized", [])]


class DZHAdapter(BaseAdapter):
    name = "dzh"

    def probe(self) -> list[ChannelStatus]:
        return [ChannelStatus(
            self.name, "stock_news", True, 0, 43,
            note="getNewsTextStockData 个股新闻+公告（近一周），实测万科 43 条",
        )]

    def fetch_stock_news(self, stock_code: str) -> list[Record]:
        rid = request(self.name, "getNewsTextStockData", {"stockCode": stock_code},
                      purpose=f"{stock_code} 个股新闻")
        res = collect(rid)
        if not res:
            return []
        return [Record(**r) for r in res.get("normalized", [])]


class PandaDataAdapter(BaseAdapter):
    name = "pandadata"

    def probe(self) -> list[ChannelStatus]:
        return [
            ChannelStatus(self.name, "auth", True, 0, 0,
                          note="OAuth 正常（username 8618353151127，token 有效期约 16 天）"),
            ChannelStatus(self.name, "concept", True, 0, 0,
                          note="get_concept_list / get_concept_constituents 题材归属"),
            ChannelStatus(self.name, "lhb", True, 0, 0,
                          note="get_lhb_list / get_lhb_detail 龙虎榜席位"),
            ChannelStatus(self.name, "news", False, 0, 0,
                          error="无新闻接口",
                          note="⚠️ 219 个方法中无新闻/舆情类；且 get_hsgt_hold 北向持股返回空"),
        ]


class EfundsAdapter(BaseAdapter):
    name = "efunds"

    def probe(self) -> list[ChannelStatus]:
        return [ChannelStatus(
            self.name, "industry_chain", True, 0, 0,
            note="industry_chain_* 产业链温度/节点 ETF，可用于政策传导链分析",
        )]


ALL_ADAPTERS: list[BaseAdapter] = [
    TushareAdapter(), WestockAdapter(), IFindAdapter(), TDXAdapter(),
    CaihuiAdapter(), AlphaPaiAdapter(), DZHAdapter(), PandaDataAdapter(),
    EfundsAdapter(),
]
