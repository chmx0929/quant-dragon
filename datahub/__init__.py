# -*- coding: utf-8 -*-
"""datahub —— 多数据源统一适配层。

设计目标
--------
1. **可探测**：每个通道暴露 `probe()`，返回 ChannelStatus（连通性/延迟/样例条数）。
2. **可替换**：上层引擎只依赖统一 Record 结构，不关心底层是 tushare 还是 MCP。
3. **可降级**：同一能力（如"政策新闻"）可挂多个通道，按优先级自动降级。

通道清单（2026-09-30 实测）
--------------------------
| 通道        | 政策利好利空 | 涨停/梯队 | 备注                          |
|-------------|-------------|-----------|-------------------------------|
| tushare     | ✅ cctv/major| ✅ limit_d | token 有效至 2027-02-27        |
| westock     | ✅ 快讯       | ⚠️ 有限    | 腾讯自选股 24h 快讯             |
| ifind       | ✅ 热点+情感  | ⚠️         | 支持 正面/负面/中性 方向筛选     |
| tdx         | ✅ 资讯/公告  | ✅         | 问小达，支持日期结构化          |
| caihui      | ✅ 舆情+情感  | ❌         | 企业级情感标签，语义检索        |
| alphapai    | ✅ 研报+纪要  | ⚠️         | 投研 RAG，召回质量高            |
| dzh         | ✅ 个股新闻   | ✅ K线      | 大智慧，个股维度                |
| pandadata   | ❌ 无新闻     | ❌ 无权限   | 219 方法可列但 `200103`（授权≠数据权限）  |
| efunds      | ⚠️ 产业链     | ❌         | 易方达，行业温度                |
"""
from .adapters.base import ChannelStatus, Record
from .registry import REGISTRY, probe_all

__all__ = ["ChannelStatus", "Record", "REGISTRY", "probe_all"]
