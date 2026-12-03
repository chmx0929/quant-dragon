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
guojin     ✅ block_core_stocks        板块核心个股（实测 5 条，申万 HY/HZ 口径）
           ✅ stock_realtime           快照级行情（无逐笔/委托队列）
           ❌ block_ranking            4 次调用均空数组（2026-11-12 实测）
           ⚠️ block_analysis_data      板块诊断 22 字段；本次未探针
pandadata  ❌ 业务无权限(200103)    概念/龙虎方法存在但**调不通**（2026-10-24 实测）

★ 重要口径：本文件里各 `probe()` 返回的 `ok` / `sample_count` 是**声明式**的
  （基于上表 2026-09-30 的实测结论），**不是**本次调用的真实结果 —— Python 侧
  发起不了 MCP 调用，只能等 Agent 桥回填。因此「`probe()` 全绿」不等于
  「此刻全部可连通」，真实连通性必须以 `logs/mcp_queue/` 的回收结果复核。
"""
from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any

from .base import BaseAdapter, ChannelStatus, Record
from .guojin_adapter import GuojinAdapter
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
    """腾讯自选股 —— 24h 快讯（带 A股/港股/宏观/美股 分类标签）。"""

    name = "westock"

    def probe(self) -> list[ChannelStatus]:
        """声明式状态（24h 快讯能力）；`ok/sample_count` 非本次真实调用结果。"""
        return [ChannelStatus(
            self.name, "flash_news", True, 0, 50,
            note="data_flash_news_search 24h 快讯；支持 label 分类(A股/港股/宏观/美股)",
        )]

    def fetch_flash_news(self, keyword: str = "政策", limit: int = 50, **kw) -> list[Record]:
        """按关键词取 24h 快讯（走文件桥：登记请求 → Agent 执行 → `collect` 回收）。

        ★ 桥是**异步**的：`collect` 拿不到结果时返回 `[]`，与本通道「当天确实没新闻」
          在返回值上**无法区分**。要判「接口挂了」必须看 `ChannelStatus` 或直接复核桥队列。
        """
        rid = request(self.name, "data_flash_news_search",
                      {"keyword": keyword, "limit": limit},
                      purpose="24h 政策快讯")
        res = collect(rid)
        if not res:
            return []
        return [Record(**r) for r in res.get("normalized", [])]


class IFindAdapter(BaseAdapter):
    """同花顺 iFinD —— 热点资讯，可按正面/负面/中性筛选（情感标签来自源侧，优于关键词兜底）。"""

    name = "ifind"

    def probe(self) -> list[ChannelStatus]:
        """声明式状态（热点资讯 + 方向筛选）；非本次真实调用结果。"""
        return [ChannelStatus(
            self.name, "trending_news", True, 0, 10,
            note="search_trending_news 支持 time_scope(6h/24h/近一周) + sensitive(正面/负面/中性/全部)",
        )]

    def fetch_policy_news(self, sensitive: str = "全部", size: int = 20, **kw) -> list[Record]:
        """取近 24h 热点资讯，`sensitive` 直接透传给源侧（"正面"/"负面"/"中性"/"全部"）。"""
        rid = request(self.name, "search_trending_news",
                      {"time_scope": "24小时", "sensitive": sensitive, "size": size},
                      purpose=f"热点资讯·{sensitive}")
        res = collect(rid)
        if not res:
            return []
        return [Record(**r) for r in res.get("normalized", [])]


class TDXAdapter(BaseAdapter):
    """通达信 —— 资讯 / 公告 / 研报三类，均支持 bdate/edate 结构化日期。"""

    name = "tdx"

    def probe(self) -> list[ChannelStatus]:
        """声明式状态（资讯/公告/研报三项）；非本次真实调用结果。"""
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
        """按日期闭区间取政策利好快讯（`bdate`/`edate` 为 8 位或源侧可解析格式）。"""
        rid = request(self.name, "wenda_news_query",
                      {"query": "政策利好 快讯", "bdate": bdate, "edate": edate,
                       "keywords": keywords},
                      purpose="政策利好快讯")
        res = collect(rid)
        if not res:
            return []
        return [Record(**r) for r in res.get("normalized", [])]


class CaihuiAdapter(BaseAdapter):
    """财汇 —— 语义检索新闻，带**企业级**情感标签（company_sentiment）+ 负面舆情指数。"""

    name = "caihui"

    def probe(self) -> list[ChannelStatus]:
        """声明式状态：**连接器当前处于 disabled ⇒ 一律 ok=False**（2026-10-24 实测）。

        ★ 能力客观存在（下列 note 是 2026-09-30 的实测结论），但**此刻不可调用**：
          会话的连接器状态为 `caihui-mcp: disabled`（用户侧关闭），任何调用都不会到达上游。
        ★ 判可用性只认「此刻能否拿到数据」，不认「曾经拿到过」—— 否则体检假绿，
          编排层会去用一条根本不响应的通道。
        ★ 用户重新启用后，把这三条改回 True 并更新本文档的日期即可。
        """
        _off = "连接器已禁用（caihui-mcp: disabled），当前不可调用"
        return [
            ChannelStatus(self.name, "news_semantic", False, 0, 0, error=_off,
                          note="能力存在：search_news_semantic 语义检索，带 "
                               "company_sentiment 企业级情感标签(正面/中性/负面)"),
            ChannelStatus(self.name, "negative_index", False, 0, 0, error=_off,
                          note="能力存在：企业负面舆情指数（近三年，VIP 权益）"),
            ChannelStatus(self.name, "research_report", False, 0, 0, error=_off,
                          note="能力存在：研报检索（部分需券商白名单）"),
        ]

    def fetch_policy_news(self, query: str, date: str = "近三天", **kw) -> list[Record]:
        """语义检索政策舆情；`date` 用源侧自然语言窗口（"近三天"等），非 8 位日期。"""
        rid = request(self.name, "search_news_semantic",
                      {"query": query, "date": date},
                      purpose="政策舆情语义检索")
        res = collect(rid)
        if not res:
            return []
        return [Record(**r) for r in res.get("normalized", [])]


class AlphaPaiAdapter(BaseAdapter):
    """Alpha 派 —— 投研 RAG 召回（研报 / 纪要 / 社媒 / 公告混合），适合找「政策落地的产业链依据」。"""

    name = "alphapai"

    def probe(self) -> list[ChannelStatus]:
        """声明式状态（投研 RAG + 公告检索）；非本次真实调用结果。"""
        return [
            ChannelStatus(self.name, "knowledge_recall", True, 0, 17,
                          note="recall_knowledge 投研 RAG，实测 17 条（研报+社媒+公告）"),
            ChannelStatus(self.name, "announcements", True, 0, 0,
                          note="search_announcements 公告检索"),
        ]

    def fetch_policy_news(self, query: str, start: str, end: str, **kw) -> list[Record]:
        """按时间窗召回投研知识（`recallType=ann,report,social_media`，不限于新闻）。"""
        rid = request(self.name, "recall_knowledge",
                      {"query": query, "recallType": "ann,report,social_media",
                       "startTime": start, "endTime": end},
                      purpose="投研知识召回")
        res = collect(rid)
        if not res:
            return []
        return [Record(**r) for r in res.get("normalized", [])]


class DZHAdapter(BaseAdapter):
    """大智慧 —— 个股新闻 + 公告（近一周），按股票代码取，用于个股事件面。"""

    name = "dzh"

    def probe(self) -> list[ChannelStatus]:
        """声明式状态（个股新闻）；非本次真实调用结果。"""
        return [ChannelStatus(
            self.name, "stock_news", True, 0, 43,
            note="getNewsTextStockData 个股新闻+公告（近一周），实测万科 43 条",
        )]

    def fetch_stock_news(self, stock_code: str) -> list[Record]:
        """取单只票近一周新闻与公告（`stock_code` 用源侧格式，如 000002.SZ）。"""
        rid = request(self.name, "getNewsTextStockData", {"stockCode": stock_code},
                      purpose=f"{stock_code} 个股新闻")
        res = collect(rid)
        if not res:
            return []
        return [Record(**r) for r in res.get("normalized", [])]


class PandaDataAdapter(BaseAdapter):
    """PandaData —— **无新闻能力**（219 个方法里没有新闻/舆情），只有题材归属与龙虎榜。

    保留在注册表里是因为 `concept` / `lhb` 两项对题材与席位分析有用；
    `news` 一项显式 `ok=False` —— 不要指望它能补新闻缺口。
    """

    name = "pandadata"

    def probe(self) -> list[ChannelStatus]:
        """声明式状态：**OAuth 正常、但业务无数据权限**（2026-10-24 实测 200103）。

        ★ 实测证据（本次）：
          - `pandadata_auth_status` → `ok=true, reauth_required=false, data_mode=gateway`
          - `pandadata_list_methods` → 正常列出 **219** 个方法
          - `pandadata_call_pandadata("get_last_trade_date")` → `gateway.code=200103`
          - `pandadata_call_pandadata("get_trade_cal", ...)` → 同样 `200103`
          ⇒ 结论：**套餐无 API 访问权限**，任何 get_* 业务方法都调不通。

        ⚠️ `concept` / `lhb` 此前标 `True` 是**假绿**（2026-10-24 修）：授权正常 + 文档可列
           ≠ 数据可调，体检会把这条通道算作"可用"，实际一次都拿不到数据。
           这正是 README 反复强调的那类失效 —— 判可用性必须用**业务探针**。
        """
        return [
            ChannelStatus(self.name, "auth", True, 0, 0,
                          note="OAuth 正常（username 8618353151127，data_mode=gateway）"),
            ChannelStatus(self.name, "concept", False, 0, 0,
                          error="200103 API访问权限不足",
                          note="get_concept_list / get_concept_constituents 实测不可调用"),
            ChannelStatus(self.name, "lhb", False, 0, 0,
                          error="200103 API访问权限不足",
                          note="get_lhb_list / get_lhb_detail 实测不可调用"),
            ChannelStatus(self.name, "news", False, 0, 0,
                          error="无新闻接口",
                          note="⚠️ 219 个方法中无新闻/舆情类；且 get_hsgt_hold 北向持股返回空"),
        ]


class EfundsAdapter(BaseAdapter):
    """易方达 —— 产业链温度 / 节点 ETF，用于「政策 → 产业链 → 标的」的传导验证。"""

    name = "efunds"

    def probe(self) -> list[ChannelStatus]:
        """声明式状态（产业链温度）；非本次真实调用结果。"""
        return [ChannelStatus(
            self.name, "industry_chain", True, 0, 0,
            note="industry_chain_* 产业链温度/节点 ETF，可用于政策传导链分析",
        )]


ALL_ADAPTERS: list[BaseAdapter] = [
    TushareAdapter(), WestockAdapter(), IFindAdapter(), TDXAdapter(),
    CaihuiAdapter(), AlphaPaiAdapter(), DZHAdapter(), PandaDataAdapter(),
    EfundsAdapter(), GuojinAdapter(),
]
