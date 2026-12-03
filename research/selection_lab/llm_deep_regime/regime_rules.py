#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""regime 条件 LLM 规则扩展（DeepSeek-V4.1-Flash 研究代理用自然语言推理生成）。

原则
====
1. **原规则一条不改**：llm_deep/llm_rules.py 的 9 条日级闸门 + 8 条个股/题材过滤原样保留
   （直接 import，不复制、不改写），本文件只是在其上追加 regime 条件版本。
2. **只用 T 日收盘可知信息**：所有条件只读信号日 T 的指数涨幅/均线位置/5 日涨幅/宽度/
   成交额放大/波动分位，以及个股 T 日收盘的 ret5/mom3/ATR/换手/题材，没有任何 T+1 及以后数据。
3. **regime 变量本身也是 PIT**：volq = 当日全市场涨跌离散度在过去 250 个交易日中的分位
   （含当日、只用已发生）；trend = 上证收盘是否在 MA20 之上。

为什么需要 regime 条件
======================
诊断显示 2026 折的分布与 2025 两折不同：波动分位均值 0.62（2025 只有 0.46~0.51）、
趋势占比 0.555（2025 为 0.68~0.77）、risk_on 占比 0.35（2025 为 0.47~0.49）。
同一个固定门槛（宽度>55%）在高波动/低趋势期等于「放松」，因为高波动期宽度天然更容易
越线；因此把门槛按 regime 做条件化，并在高波动期加「不追大阳线 / 只做低波动票」的约束。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

import regime_lib as L

LR = L.LR


# ---------------- 派生列缓存 ----------------
def _ensure(df):
    """加派生列（只在 T 日信息上求值；按 df 缓存，避免重复计算）。"""
    if "_rk_ret5" not in df.columns:
        g = df.groupby("signal_date")
        df["_rk_ret5"] = g["ret5"].rank(pct=True).values
        df["_rk_mom3"] = g["mom3"].rank(pct=True).values
        df["_rk_atr"] = g["atr_pct"].rank(pct=True).values
        df["_volhi"] = (df["volhi"].values > 0).astype(int)
    return df


def _s(x):
    return pd.Series(np.asarray(x, bool), index=None)


# ---------------- 追加的日级闸门（T 日可见） ----------------
GATES = {
    "gate_regime": {
        "desc": "上证涨幅>0 且 宽度>（高波动期 0.60 / 低波动期 0.48）",
        "why": "LLM regime 规则：高波动期单日指数上涨更多是噪声，需要更宽的赚钱效应确认；"
               "低波动期窄幅普涨更可持续，可放宽宽度门槛以保留样本。",
        "fn": lambda d: (np.asarray(d.idx_pct) > 0)
                        & (np.asarray(d.breadth) > np.where(np.asarray(d._volhi) > 0, 0.60, 0.48)),
    },
    "gate_regime_nochase": {
        "desc": "上证涨幅>0、宽度>0.50、5日涨幅<4%，且（高波动期 当日涨幅<2%）",
        "why": "LLM regime 规则：原 gate_no_overext 只按 5 日累计涨幅防透支；2026 高波动期"
               "里单日大阳线（>2%）后 3 日相对收益更容易回吐，因此在 volhi 时再加一层当日涨幅上限。",
        "fn": lambda d: (np.asarray(d.idx_pct) > 0) & (np.asarray(d.breadth) > 0.50)
                        & (np.asarray(d.idx_ret5) < 0.04)
                        & ((np.asarray(d._volhi) == 0) | (np.asarray(d.idx_pct) < 2.0)),
    },
    "gate_lowvol": {
        "desc": "gate_loose + 只做波动分位<0.85 的交易日",
        "why": "LLM regime 规则：涨跌离散度处于历史最极端 15% 的交易日，次日溢价方向不可控，"
               "3 日持有期里相对上证胜率被尾部噪声主导，直接不参与。",
        "fn": lambda d: (np.asarray(d.idx_pct) > 0) & (np.asarray(d.breadth) > 0.5)
                        & (np.asarray(d.volq) < 0.85),
    },
}

# ---------------- 追加的个股/题材过滤（T 日可见） ----------------
FILTERS = {
    "f_no_chase5": {
        "desc": "剔除当日 ret5 处于候选池前 20% 的票（不追 5 日已大涨）",
        "why": "LLM 交易结构规则：Top1 排序模型倾向于挑最强势票，但 5 日涨幅分位最高的一档在"
               "3 日窗口里均值回复概率最大；该规则直接剪掉这个尾部。",
        "fn": lambda d: np.asarray(d._rk_ret5) < 0.8,
    },
    "f_no_chase_mom3": {
        "desc": "剔除当日 mom3 处于候选池前 20% 的票",
        "why": "LLM 交易结构规则：3 日动量的极端值同样是「已经走完一段」的信号，与 ret5 规则互补。",
        "fn": lambda d: np.asarray(d._rk_mom3) < 0.8,
    },
    "f_vol_regime_atr": {
        "desc": "高波动期 ATR%<5，低波动期 ATR%<7",
        "why": "LLM regime 规则：原 f_atr_lt7 是固定门槛；volhi 期整体波动抬高，固定 7% 反而变宽，"
               "应同步收紧到 5%，让 3 日窗口的方差回到同一水平。",
        "fn": lambda d: np.asarray(d.atr_pct) < np.where(np.asarray(d._volhi) > 0, 5.0, 7.0),
    },
    "f_combo_regime": {
        "desc": "LLM 原组合(f_combo_llm) + 不追 5 日大涨 + regime 条件 ATR",
        "why": "LLM：把「不拥挤/非僵尸题材/低换手」与「不追高/波动与 regime 匹配」合并，"
               "是本研究的主推规则集。",
        "fn": lambda d: (np.asarray(LR.FILTERS["f_combo_llm"]["fn"](d))
                         & (np.asarray(d._rk_ret5) < 0.8)
                         & (np.asarray(d.atr_pct) < np.where(np.asarray(d._volhi) > 0, 5.0, 7.0))),
    },
    "f_tech_lowatr": {
        "desc": "科技题材 + ATR%<7 + 不追 5 日大涨",
        "why": "LLM：科技产业趋势在 3 日窗口延续性最好，但必须过滤掉已经加速的高波动个股。",
        "fn": lambda d: (np.asarray(d.theme.isin(LR.TECH))
                         & (np.asarray(d.atr_pct) < 7)
                         & (np.asarray(d._rk_ret5) < 0.8)),
    },
}


def _ensure_df(df):
    return _ensure(df)


ALL_GATES = {**LR.GATES, **GATES}
ALL_FILTERS = {**LR.FILTERS, **FILTERS}


def gate_mask_any(df, name: str) -> np.ndarray:
    _ensure(df)
    fn = ALL_GATES[name]["fn"]
    return np.asarray(fn(df), bool)


def filter_mask_any(df, name: str) -> np.ndarray:
    _ensure(df)
    fn = ALL_FILTERS[name]["fn"]
    return np.asarray(fn(df), bool)


ORIGIN = {
    "gate_regime": "DeepSeek-V4.1-Flash (regime 扩展)",
    "gate_regime_nochase": "DeepSeek-V4.1-Flash (regime 扩展)",
    "gate_lowvol": "DeepSeek-V4.1-Flash (regime 扩展)",
    "f_no_chase5": "DeepSeek-V4.1-Flash (regime 扩展)",
    "f_no_chase_mom3": "DeepSeek-V4.1-Flash (regime 扩展)",
    "f_vol_regime_atr": "DeepSeek-V4.1-Flash (regime 扩展)",
    "f_combo_regime": "DeepSeek-V4.1-Flash (regime 扩展)",
    "f_tech_lowatr": "DeepSeek-V4.1-Flash (regime 扩展)",
}


def describe() -> dict:
    out = {}
    for k, v in {**LR.GATES, **GATES}.items():
        out[k] = {"kind": "gate", "desc": v["desc"], "why": v["why"],
                  "origin": ORIGIN.get(k, "llm_deep/llm_rules.py（原规则，未改动）")}
    for k, v in {**LR.FILTERS, **FILTERS}.items():
        out[k] = {"kind": "filter", "desc": v["desc"], "why": v["why"],
                  "origin": ORIGIN.get(k, "llm_deep/llm_rules.py（原规则，未改动）")}
    return out
