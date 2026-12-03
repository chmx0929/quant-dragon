#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""LLM 生成的题材/事件/文本规则库（可回测、且在信号日 T 即可知）。

来源声明
========
本文件中的规则由 DeepSeek-V4.1-Flash 研究子代理（当前 LLM）**用自然语言推理生成**，
不是从测试期数据拟合出来的，也没有调用外部 LLM API（无可用 API；不伪造调用）。
每条规则都写明「LLM 推理依据」和「T 日可见性」；回测只在信号日 T 的收盘信息上求值。
规则的选择逻辑见 run_deep.py：只作为「先验规则集」直接做 OOS，不做测试期调参。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

# ---------- LLM 生成的题材文本分类（对 40 个生产题材名做语义归桶）----------
TECH = {  # AI/算力/半导体/智能硬件：产业趋势延续性强，强市中相对收益更容易延续
    "算力租赁", "存储芯片", "网络安全", "数据安全", "虚拟数字人", "智能座舱",
    "AI眼镜", "虚拟电厂", "第三代半导体", "OLED", "华为鲲鹏", "多模态AI", "汽车芯片",
}
ZOMBIE = {  # 政策/区域/权重题材：靠传闻驱动、缺少持续产业催化，强市里弹性低、易一日游
    "物业管理", "PPP概念", "参股银行", "证金持股", "共同富裕示范区", "雄安新区",
    "新疆振兴", "中俄贸易概念",
}
CONSUMER = {"IP经济(谷子经济)", "文化传媒概念", "旅游概念", "家用电器", "元宇宙",
            "医药电商", "流感", "仿制药一致性评价"}
RESOURCE = {"小金属概念", "天然气", "钠离子电池", "合成生物", "固废处理"}
OTHER = {"安防", "华为汽车", "高铁", "冷链物流", "大飞机", "新股与次新股"}


def theme_bucket(name: str) -> str:
    if name in TECH:
        return "tech"
    if name in ZOMBIE:
        return "zombie"
    if name in CONSUMER:
        return "consumer"
    if name in RESOURCE:
        return "resource"
    return "other"


# ---------- 日级事件闸门（只用 T 日收盘可知的指数/宽度/成交额）----------
GATES = {
    "gate_baseline": {
        "desc": "基线生产闸门：上证涨幅>0.5% 且 市场宽度>55%",
        "why": "LGBM 基线口径，用作对照。",
        "fn": lambda d: (d.idx_pct > 0.5) & (d.breadth > 0.55),
    },
    "gate_loose": {
        "desc": "上证涨幅>0 且 宽度>50%",
        "why": "LLM：3 日持有需要「指数不逆风 + 多数股票在涨」的持续性，门槛放松到 0 以扩样本。",
        "fn": lambda d: (d.idx_pct > 0) & (d.breadth > 0.5),
    },
    "gate_looser": {
        "desc": "上证涨幅>0 且 宽度>45%",
        "why": "LLM：宽度 45%~50% 常见于「权重搭台、题材唱戏」，若模型选股强可参与。",
        "fn": lambda d: (d.idx_pct > 0) & (d.breadth > 0.45),
    },
    "gate_no_overext": {
        "desc": "上证涨幅>0、宽度>50%，且指数 5 日涨幅<4%",
        "why": "LLM 事件规则：指数已连阳 5 日累计涨超 4% 时，第 3 日持有的均值回复风险显著抬升，"
               "不追「透支型」强势日；只做强势初期。",
        "fn": lambda d: (d.idx_pct > 0) & (d.breadth > 0.5) & (d.idx_ret5 < 0.04),
    },
    "gate_first_push": {
        "desc": "上证涨幅>0、宽度>50%，且指数 5 日涨幅<2%",
        "why": "LLM 事件规则：偏好「强势首日/初期」（5 日累计<2%），此时资金刚开始定价，3 日延续概率更高。",
        "fn": lambda d: (d.idx_pct > 0) & (d.breadth > 0.5) & (d.idx_ret5 < 0.02),
    },
    "gate_volume": {
        "desc": "上证涨幅>0、宽度>50%，且全市场成交额放大>1.0 倍",
        "why": "LLM 事件规则：放量是增量资金入场的确认；缩量强势日多为存量博弈，3 日相对收益易回吐。",
        "fn": lambda d: (d.idx_pct > 0) & (d.breadth > 0.5) & (d.amt_ratio > 1.0),
    },
    "gate_not_ext_vol": {
        "desc": "上证涨幅>0、宽度>50%、5日<4% 且 放量>1.0",
        "why": "LLM 事件规则组合：强势初期 + 增量资金确认（两个先验条件同时满足）。",
        "fn": lambda d: (d.idx_pct > 0) & (d.breadth > 0.5) & (d.idx_ret5 < 0.04) & (d.amt_ratio > 1.0),
    },
    "gate_breadth_only": {
        "desc": "只要求宽度>50%",
        "why": "LLM：宽度比指数点位更接近「可交易赚钱效应」；仅用宽度避免指数涨幅门槛砍掉样本。",
        "fn": lambda d: d.breadth > 0.5,
    },
    "gate_all": {
        "desc": "无日级闸门",
        "why": "消融对照：检验日级规则是否真的贡献。",
        "fn": lambda d: pd.Series(True, index=d.index),
    },
}


# ---------- 个股/题材级文本规则（T 日可知）----------
FILTERS = {
    "f_all": {
        "desc": "无个股过滤",
        "why": "消融对照。",
        "fn": lambda d: pd.Series(True, index=d.index),
    },
    "f_no_new": {
        "desc": "剔除「新股与次新股」题材",
        "why": "LLM 文本规则：次新股无 20 日以上可比历史，波动由解禁/情绪主导，深度序列模型与 LLM 规则都缺少稳定先验。",
        "fn": lambda d: d.theme != "新股与次新股",
    },
    "f_no_zombie": {
        "desc": "剔除政策/区域/权重类题材（物业管理、PPP、参股银行、证金持股、共同富裕、雄安、新疆、中俄贸易）",
        "why": "LLM 题材语义规则：这类题材的名字指向政策传闻或权重护盘，缺少产业订单/技术迭代的持续催化，"
               "历史上多为一日游；3 日持有期里相对上证的胜率被摊薄。",
        "fn": lambda d: ~d.theme.isin(ZOMBIE),
    },
    "f_tech": {
        "desc": "只做 AI/算力/半导体/智能硬件题材",
        "why": "LLM 题材语义规则：强市里资金偏好产业趋势清晰、可讲 3 日以上逻辑的科技硬件主线。",
        "fn": lambda d: d.theme.isin(TECH),
    },
    "f_heat_le4": {
        "desc": "题材内当日涨停/准涨停数<=4",
        "why": "LLM 拥挤度规则：题材内涨停数>=5 表示情绪已高度拥挤，次日溢价常被兑现；3 日持有更易吃回撤。",
        "fn": lambda d: d.heat <= 4,
    },
    "f_streak_le3": {
        "desc": "题材连续上榜天数<=3",
        "why": "LLM 题材生命周期规则：题材连续第 4 天以上上榜通常是退潮前夜，接力风险高。",
        "fn": lambda d: d.streak <= 3,
    },
    "f_turn_lt15": {
        "desc": "换手率<15%",
        "why": "LLM 交易结构规则：单日换手>15% 说明筹码大换手、次日分歧大，3 日相对收益不稳定。",
        "fn": lambda d: d.turnover < 15,
    },
    "f_atr_lt7": {
        "desc": "ATR%<7",
        "why": "LLM 波动规则：ATR%>7 的高波动票在 3 日窗口里相对收益方差过大，胜率被噪声吞掉。",
        "fn": lambda d: d.atr_pct < 7,
    },
    "f_combo_llm": {
        "desc": "LLM 主组合：非次新、非僵尸题材、题材热度<=4、连榜<=3、换手<15、ATR<7",
        "why": "LLM 把上面 6 条独立先验合并为一条可执行规则；不针对任何测试期结果调参。",
        "fn": lambda d: ((d.theme != "新股与次新股") & (~d.theme.isin(ZOMBIE))
                         & (d.heat <= 4) & (d.streak <= 3)
                         & (d.turnover < 15) & (d.atr_pct < 7)),
    },
}

PRIMARY_GATE = "gate_no_overext"
PRIMARY_FILTER = "f_combo_llm"
