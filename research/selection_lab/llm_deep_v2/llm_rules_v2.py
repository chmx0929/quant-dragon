#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""LLM 生成的规则库 v2（DeepSeek-V4.1-Flash 研究子代理先验，非测试期拟合）。

来源与 v1 相同：本 LLM 用自然语言推理写出规则，只依赖信号日 T 收盘可知信息；
未调用外部 LLM API（无可用 API，不伪造调用）。v1 规则原样复用（import），
v2 新增的规则逐条给出推理依据。所有阈值均为先验值，未在测试折上调参。
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT / "research/selection_lab/llm_deep"))
import llm_rules as LR  # noqa: E402  只读复用 v1 的 9 条闸门 + 8 条过滤

ALL_GATES = dict(LR.GATES)
ALL_FILTERS = dict(LR.FILTERS)

# ---------------- v2 日级闸门（T 日收盘可见） ----------------
ALL_GATES.update({
    "gate_v2_primary": {
        "desc": "指数涨幅>0、宽度>50%、指数5日涨幅<5%、成交额比>0.85",
        "why": "LLM v2 主闸门：3 日持有需要「指数不逆风 + 多数票在涨 + 不是连阳透支 + 不是缩量」；"
               "5% 与 0.85 都是先验常识阈值（连阳 5 日涨超 5% 后 3 日均值回复风险高；"
               "全市场成交额低于 5 日均额 85% 说明增量资金离场）。",
        "fn": lambda d: ((d.idx_pct > 0) & (d.breadth > 0.5) & (d.idx_ret5 < 0.05)
                         & (d.amt_ratio > 0.85)),
    },
    "gate_v2_trend": {
        "desc": "宽度>52% 且 指数5日涨幅>-2% 且 当日指数涨幅>-0.5%",
        "why": "LLM v2：相对上证的胜率在「赚钱效应尚在、趋势没破」的日子里更稳；"
               "不要求当日一定红盘（放宽 -0.5%），以增加可开仓天数把 n 拉到 80+。",
        "fn": lambda d: ((d.breadth > 0.52) & (d.idx_ret5 > -0.02) & (d.idx_pct > -0.5)),
    },
    "gate_v2_vol": {
        "desc": "指数涨幅>0.2、宽度>52%、成交额比>1.0",
        "why": "LLM v2：放量突破日（涨幅+宽度+量能三重确认）是最典型的强势延续环境。",
        "fn": lambda d: ((d.idx_pct > 0.2) & (d.breadth > 0.52) & (d.amt_ratio > 1.0)),
    },
    "gate_v2_noext": {
        "desc": "指数涨幅>0、宽度>50%、指数5日涨幅<3%",
        "why": "LLM v2：比 v1 no_overext(4%) 更严的透支过滤，只做强势初期。",
        "fn": lambda d: ((d.idx_pct > 0) & (d.breadth > 0.5) & (d.idx_ret5 < 0.03)),
    },
    "gate_v2_wide": {
        "desc": "宽度>48% 且 当日指数涨幅>-0.3%",
        "why": "LLM v2：最宽松口径，用于检验「扩样本换 n」是否值得（不追大涨也不接大跌）。",
        "fn": lambda d: ((d.breadth > 0.48) & (d.idx_pct > -0.3)),
    },
})

# ---------------- v2 个股/题材过滤（T 日收盘可见） ----------------
ALL_FILTERS.update({
    "f_v2_noext": {
        "desc": "距MA20<25%、3日动量<20%、当日涨幅<9%",
        "why": "LLM v2 透支规则：距 20 日均线 25% 以上、3 日已涨 20% 以上、或当日接近涨停的票，"
               "3 日窗口里继续跑赢指数的概率被兑现盘压低。",
        "fn": lambda d: ((d.dist20 < 25) & (d.mom3 < 20) & (d.pct < 9)),
    },
    "f_v2_liquid": {
        "desc": "lnamt>18.0（成交额充足）且 lncirc>11.5（流通市值>10 亿）",
        "why": "LLM v2 容量规则：1 仓实盘需要能进出，成交额过低的票相对上证的「超额」"
               "更多来自流动性噪声而不是定价错误。",
        "fn": lambda d: (d.lnamt > 18.0) & (d.lncirc > 11.5),
    },
    "f_v2_lowvol": {
        "desc": "ATR%<6.5 且 换手<12",
        "why": "LLM v2 波动规则（比 v1 的 ATR<7 更严）：3 日窗口里，低波动票的"
               "「跑赢指数」概率受个股特质风险拖累更小。",
        "fn": lambda d: (d.atr_pct < 6.5) & (d.turnover < 12),
    },
    "f_v2_core": {
        "desc": "LLM 核心组合：非次新、非僵尸题材、题材热度<=4、连榜<=3、ATR<7、换手<15、"
                "距MA20<30、3日动量<25、相对涨幅<8",
        "why": "LLM v2 把「题材生命周期 + 拥挤度 + 波动 + 不透支」四类独立先验合并。"
               "与 v1 f_combo_llm 的差别是加上不透支维度（dist20/mom3/rel_pct），"
               "因为 v1 的经验是放开日级闸门后，透支票是超额胜率的主要漏损来源。",
        "fn": lambda d: ((d.theme != "新股与次新股") & (~d.theme.isin(LR.ZOMBIE))
                         & (d.heat <= 4) & (d.streak <= 3) & (d.atr_pct < 7)
                         & (d.turnover < 15) & (d.dist20 < 30) & (d.mom3 < 25)
                         & (d.rel_pct < 8)),
    },
    "f_v2_vol": {
        "desc": "ATR<7、换手<15、距MA20<30、3日动量<25（只做波动/透支，不砍题材）",
        "why": "消融：把题材类规则去掉，只看「波动+不透支」这一组先验的贡献。",
        "fn": lambda d: ((d.atr_pct < 7) & (d.turnover < 15) & (d.dist20 < 30)
                         & (d.mom3 < 25)),
    },
})

PRIMARY_GATE = "gate_v2_trend"
PRIMARY_FILTER = "f_v2_core"
