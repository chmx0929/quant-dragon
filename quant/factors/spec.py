# -*- coding: utf-8 -*-
"""因子注册表：每个因子的**唯一**元数据与集合定义。

设计约束
--------
1. **顺序即契约**：`FEATURES_*` 的元组顺序就是训练矩阵的列顺序。
   Ridge/LightGBM 的列顺序在训练与推理之间必须一致，因此这里保持
   2026-11-12 之前的原始顺序，不允许为「看起来整齐」而重排。
2. **分组是推导出来的**：`FACTOR_GROUPS` 不再手写，而是按 `group` 归并。
   历史上 `net_inflow_5d` 进了 `FEATURES_V2` 却漏在分组外，
   导致消融实验把 37 维标成 36 维、且该因子从未被单独归因。
3. **缺失策略必须显式声明**：`zero` 表示代码在该因子缺失时填 0，
   `nan` 表示保留 NaN 交给下游 imputer。两者语义不同，不允许混用而不记录。

审计入口：`audit()` 返回结构化问题清单；`ensure_consistent()` 直接抛错，
供测试与训练入口调用（fail-closed，不静默带病训练）。
"""
from __future__ import annotations

from dataclasses import dataclass

GROUPS = ("base", "value", "flow", "fin", "ind", "price", "legacy",
          "tech", "quality", "analyst", "chips", "margin", "event", "valuation")
#: 生产/消融只认这 6 组；候选因子单独成组，避免「候选悄悄进 V2」。
BASE_GROUPS = ("base", "value", "flow", "fin", "ind", "price")
CANDIDATE_GROUPS = ("tech", "quality", "analyst", "chips", "margin", "event", "valuation")


@dataclass(frozen=True)
class FactorSpec:
    """一个因子的元数据。计算实现分别在 price.py / context.py / _build_rows。"""

    name: str
    group: str
    source: str
    missing: str
    desc: str

    def __post_init__(self) -> None:
        if self.group not in GROUPS:
            raise ValueError(f"{self.name}: 未知分组 {self.group}")
        if self.missing not in ("nan", "zero"):
            raise ValueError(f"{self.name}: 缺失策略必须是 nan/zero，收到 {self.missing}")


# ── 定义顺序 = 训练列顺序，勿重排 ────────────────────────────────────────────
_SPECS: tuple[FactorSpec, ...] = (
    # 基础 13 维（生产 Ridge 现役特征）
    FactorSpec("dist20", "base", "price", "zero", "收盘价相对 MA20 的偏离（%）"),
    FactorSpec("ma20_abs", "base", "price", "zero", "|dist20|，用于区分「下方远离」与「上方远离」"),
    FactorSpec("lnamt", "base", "price", "zero", "20 日均额的 log（千元口径）"),
    FactorSpec("vr", "base", "price", "zero", "当日成交额 / 前 5 日均额（不含当日）"),
    FactorSpec("pct", "base", "price", "zero", "当日涨跌幅（%）"),
    FactorSpec("heat", "base", "theme", "zero", "所属题材当日涨停家数"),
    FactorSpec("turnover", "base", "price", "zero", "当日换手率（%）"),
    FactorSpec("lncirc", "base", "price", "zero", "流通市值的 log（万元口径）"),
    FactorSpec("atr_pct", "base", "price", "zero", "ATR / 入场中价（%），风险距离"),
    FactorSpec("idx_pct", "base", "market", "zero", "上证指数当日涨跌幅（%）"),
    FactorSpec("regime_up", "base", "market", "zero", "市场状态是否为 up（0/1）"),
    FactorSpec("regime_down", "base", "market", "zero", "市场状态是否为 down（0/1）"),
    FactorSpec("c3_rank", "base", "model", "zero", "c_all3 规则分的横截面分位（20 日均额口径）"),

    # 估值（扩展 1/3）
    FactorSpec("pe_ttm", "value", "valuation", "nan", "PE_TTM，来自 pe_panel 当日行"),

    # 资金流：大单/特大单/小单净流入占成交额
    FactorSpec("lg", "flow", "flow", "nan", "大单净流入占比（当日）"),
    FactorSpec("elg", "flow", "flow", "nan", "特大单净流入占比（当日）"),
    FactorSpec("sm", "flow", "flow", "nan", "小单净流入占比（当日）"),
    FactorSpec("lg5", "flow", "flow", "nan", "大单净流入占比 5 日均值"),
    FactorSpec("elg5", "flow", "flow", "nan", "特大单净流入占比 5 日均值"),

    # 财务 PIT
    FactorSpec("roe", "fin", "financial", "nan", "ROE（按公告日 ann_date 取最近一期）"),
    FactorSpec("ocf_to_np", "fin", "financial", "nan", "经营现金流 / 归母净利，盈利质量"),

    # 行业/市场结构
    FactorSpec("ind_rel", "ind", "industry", "nan", "个股涨幅 − 所属行业中位数涨幅（%）"),
    FactorSpec("breadth", "ind", "market", "nan", "全市场上涨家数占比"),
    FactorSpec("lu_ratio", "ind", "market", "nan", "涨停家数 / 全市场家数"),

    # 量价扩展
    FactorSpec("mom5", "price", "price", "nan", "5 日动量（%）"),
    FactorSpec("mom10", "price", "price", "nan", "10 日动量（%）"),
    FactorSpec("mom20", "price", "price", "nan", "20 日动量（%）"),
    FactorSpec("vol20", "price", "price", "nan", "20 日日收益标准差（%）"),
    FactorSpec("skew20", "price", "price", "nan", "20 日日收益偏度（总体三阶矩）"),
    FactorSpec("rsi14", "price", "price", "nan", "RSI14（0~100）"),
    FactorSpec("boll_pos", "price", "price", "nan", "布林带内位置（0=下轨，1=上轨）"),
    FactorSpec("new_high20", "price", "price", "nan", "是否创 20 日新高（0/1）"),
    FactorSpec("amt_ratio", "price", "price", "nan", "前 5 日均额 / 前 20 日均额"),

    # 估值分位 / 行业动量 / 资金流持续性
    FactorSpec("pe_pct", "value", "valuation", "nan", "PE_TTM 在过去 250 个交易日中的分位"),
    FactorSpec("ind_mom5", "ind", "industry", "nan", "所属行业 5 日收益中位数（小数，未乘 100）"),
    FactorSpec("lg_days", "flow", "flow", "nan", "大单连续净流入天数（自 T 日向前）"),
    FactorSpec("net_inflow_5d", "flow", "flow", "zero",
               "主力资金 5 日累计净流入（万元）；★ 缺面板时填 0，与真实 0 不可区分，已知口径缺陷"),

    # 旧版 19 维专有（FEATURES_FULL 用；扩展集不再引用）
    FactorSpec("mom3", "legacy", "price", "zero", "3 日动量（%）"),
    FactorSpec("ret5", "legacy", "price", "zero", "5 日累计收益（%）"),
    FactorSpec("close_pos", "legacy", "price", "zero", "收盘在当日振幅中的位置（0~1）"),
    FactorSpec("streak", "legacy", "theme", "zero", "题材连续活跃天数"),
    FactorSpec("rel_pct", "legacy", "theme", "zero", "个股涨幅 − 题材内 peers 中位数（%）"),
    FactorSpec("gap", "legacy", "price", "zero", "开盘跳空幅度（%）"),

    # ── 候选因子（2026-11-12 接入；未进入生产 FEATURES_V2）──────────────────
    # 技术指标：来自 Tushare stk_factor_pro，只取与现有量价低共线的 7 个
    FactorSpec("adx14", "tech", "tech", "nan", "DMI ADX，趋势强度（0~100）"),
    FactorSpec("dmi_dir", "tech", "tech", "nan", "(PDI−MDI)/(PDI+MDI)，趋势方向（−1~1）"),
    FactorSpec("cci14", "tech", "tech", "nan", "CCI/100，顺势/超买超卖"),
    FactorSpec("mfi14", "tech", "tech", "nan", "MFI，量价资金流强弱（0~100）"),
    FactorSpec("bias6", "tech", "tech", "nan", "6 日乖离率（%）"),
    FactorSpec("kdj_j", "tech", "tech", "nan", "KDJ 的 J 值 = 3K−2D"),
    FactorSpec("wr14", "tech", "tech", "nan", "Williams %R（0~100，越高越超卖）"),

    # 财务质量：来自 fina_indicator_vip，按 ann_date PIT
    FactorSpec("gross_margin", "quality", "financial", "nan", "毛利率（%）"),
    FactorSpec("net_margin", "quality", "financial", "nan", "净利率（%）"),
    FactorSpec("debt_ratio", "quality", "financial", "nan", "资产负债率（%）"),
    FactorSpec("roe_yoy", "quality", "financial", "nan", "ROE 同比变化（百分点）"),
    FactorSpec("profit_yoy", "quality", "financial", "nan", "归母净利同比增速（%）"),
    FactorSpec("revenue_yoy", "quality", "financial", "nan", "营业收入同比增速（%）"),
    FactorSpec("ocf_to_eps", "quality", "financial", "nan", "每股经营现金流 / EPS，盈利含金量"),

    # 分析师预期：来自 report_rc 聚合
    FactorSpec("rc_cov_30", "analyst", "analyst", "nan", "近 30 日研报覆盖数"),
    FactorSpec("rc_org_30", "analyst", "analyst", "nan", "近 30 日覆盖机构数"),
    FactorSpec("rc_eps_rev_90", "analyst", "analyst", "nan", "近 90 日 EPS 一致预期变动"),
    FactorSpec("rc_buy_30", "analyst", "analyst", "nan", "近 30 日买入评级占比"),

    # 筹码：来自 cyq_perf 聚合
    FactorSpec("chip_cost15", "chips", "chips", "nan", "现价相对 15% 成本线的偏离"),
    FactorSpec("chip_cost85", "chips", "chips", "nan", "现价相对 85% 成本线的偏离"),

    # 两融：融资余额变化
    FactorSpec("margin_chg_5d", "margin", "margin", "nan", "融资余额 5 日变化率"),
    FactorSpec("margin_chg_20d", "margin", "margin", "nan", "融资余额 20 日变化率"),

    # 事件：业绩预告
    FactorSpec("forecast_pct", "event", "event", "nan", "业绩预告变动幅度中值（小数）"),

    # 估值/规模：来自 daily_basic（2022 起全历史）
    FactorSpec("bp", "valuation", "valuation", "nan", "账面市值比 = 1/PB"),
    FactorSpec("sp", "valuation", "valuation", "nan", "销售市值比 = 1/PS_TTM"),
    FactorSpec("div_yield", "valuation", "valuation", "nan", "股息率 TTM（%）"),
    FactorSpec("ln_total_mv", "valuation", "valuation", "nan", "总市值 log（万元），规模"),
)

_BY_NAME: dict[str, FactorSpec] = {s.name: s for s in _SPECS}

# ── 集合定义（顺序 = 训练列顺序；与 2026-11-12 之前逐位一致）─────────────────
FEATURES_PROD: tuple[str, ...] = (
    "dist20", "ma20_abs", "lnamt", "vr", "pct", "heat",
    "turnover", "lncirc", "atr_pct", "idx_pct", "regime_up", "regime_down", "c3_rank",
)

FEATURES_EXT: tuple[str, ...] = FEATURES_PROD + (
    "pe_ttm", "lg", "elg", "sm", "lg5", "elg5",
    "roe", "ocf_to_np", "ind_rel", "breadth", "lu_ratio",
)

#: 生产可落地的精选子集（2026-11-26）：prod + 资金流(lg/lg_days) + roe。
#: sel 集合（含 ind_mom5）在 walk-forward 上纯选股 +0.199%/笔，但 ind_mom5 需要行业动量面板，
#: 生产端落地成本高；本集合只保留 production 已有的三类数据源（量价 + 资金流面板 + PIT 财务）。
FEATURES_SEL3: tuple[str, ...] = FEATURES_PROD + ("lg", "lg_days", "roe")

#: 资金流子集（2026-11-26 研究）：prod + 5 个资金流因子。
#: 目的：把 ext（11 个增量）的增益归因到资金流本身，并缩小生产打分端的实现面。
FEATURES_FLOW: tuple[str, ...] = FEATURES_PROD + ("lg", "elg", "sm", "lg5", "elg5")

FEATURES_V2: tuple[str, ...] = FEATURES_EXT + (
    "mom5", "mom10", "mom20", "vol20", "skew20", "rsi14",
    "boll_pos", "new_high20", "amt_ratio", "pe_pct", "ind_mom5", "lg_days",
    "net_inflow_5d",
)

# 旧版全量 19 维：保留只为复现历史结论，新实验不要再用。
FEATURES_FULL: tuple[str, ...] = (
    "dist20", "ma20_abs", "lnamt", "vr", "pct", "mom3", "ret5",
    "close_pos", "heat", "streak", "rel_pct", "turnover", "lncirc", "atr_pct",
    "gap", "idx_pct", "regime_up", "regime_down", "c3_rank",
)

# 精选集：只保留三折 IC 稳定为正、且 2026 未失效的增量因子。
FEATURES_SEL: tuple[str, ...] = FEATURES_PROD + ("lg_days", "lg", "roe", "ind_mom5")

# 候选因子（2026-11-12）：已下载但未进入生产。先全量体检，再决定是否晋级。
FEATURES_CANDIDATES: tuple[str, ...] = (
    "adx14", "dmi_dir", "cci14", "mfi14", "bias6", "kdj_j", "wr14",
    "gross_margin", "net_margin", "debt_ratio",
    "roe_yoy", "profit_yoy", "revenue_yoy", "ocf_to_eps",
    "rc_cov_30", "rc_org_30", "rc_eps_rev_90", "rc_buy_30",
    "chip_cost15", "chip_cost85",
    "margin_chg_5d", "margin_chg_20d",
    "forecast_pct",
    "bp", "sp", "div_yield", "ln_total_mv",
)

#: 体检用全集：现有 37 + 候选 27。**不是生产特征集**。
FEATURES_RESEARCH: tuple[str, ...] = FEATURES_V2 + FEATURES_CANDIDATES

#: 通过「全样本 IC + 组合层」双闸门的增量因子。
#: 2026-11-12 体检 27 个候选：`profit_yoy` 过了 IC 闸门，但加入 base13 后
#: 组合层累计 +54.11% → +22.51%（−31.60pp），按纪律**不晋级**。
#: ⇒ 当前为空增量；将来晋级必须同时满足 IC 与 factor_incremental 两条。
FEATURES_ALPHA: tuple[str, ...] = FEATURES_PROD

#: 观察名单（不进生产）：profit_yoy（IC 过、组合层负）、revenue_yoy（FDR 0.117）、
#: bias6/wr14（2026 折反向）、chip_cost15（q 0.112）、roe_yoy（与 profit_yoy 相关 0.96）。
FEATURES_WATCH: tuple[str, ...] = ("profit_yoy", "revenue_yoy", "bias6", "wr14",
                                   "chip_cost15", "roe_yoy")


def _group(name: str) -> tuple[str, ...]:
    return tuple(s.name for s in _SPECS if s.group == name)


#: 分组消融用。只含生产/研究特征集的 6 个组，由注册表推导。
FACTOR_GROUPS: dict[str, tuple[str, ...]] = {g: _group(g) for g in BASE_GROUPS}
#: 候选因子分组（不进消融，直到晋级）。
CANDIDATE_GROUPS: dict[str, tuple[str, ...]] = {g: _group(g) for g in CANDIDATE_GROUPS}


def spec_of(name: str) -> FactorSpec:
    """取因子元数据；未注册直接抛 KeyError（不允许匿名因子进入训练矩阵）。"""
    return _BY_NAME[name]


def audit() -> dict:
    """返回结构化审计结果。空 issues 表示注册表与集合定义自洽。"""
    issues: list[str] = []
    seen: set[str] = set()
    for s in _SPECS:
        if s.name in seen:
            issues.append(f"重复注册：{s.name}")
        seen.add(s.name)

    for set_name, names in (("FEATURES_PROD", FEATURES_PROD), ("FEATURES_EXT", FEATURES_EXT),
                            ("FEATURES_V2", FEATURES_V2), ("FEATURES_FULL", FEATURES_FULL),
                            ("FEATURES_SEL", FEATURES_SEL),
                            ("FEATURES_FLOW", FEATURES_FLOW),
                            ("FEATURES_SEL3", FEATURES_SEL3),
                            ("FEATURES_CANDIDATES", FEATURES_CANDIDATES),
                            ("FEATURES_RESEARCH", FEATURES_RESEARCH),
                            ("FEATURES_ALPHA", FEATURES_ALPHA),
                            ("FEATURES_WATCH", FEATURES_WATCH)):
        dup = [n for n in set(names) if list(names).count(n) > 1]
        if dup:
            issues.append(f"{set_name} 内有重复：{dup}")
        unknown = [n for n in names if n not in _BY_NAME]
        if unknown:
            issues.append(f"{set_name} 含未注册因子：{unknown}")

    v2 = set(FEATURES_V2)
    grouped = {n for g, names in FACTOR_GROUPS.items() for n in names}
    missing = sorted(v2 - grouped)
    if missing:
        issues.append(f"FEATURES_V2 中未归组：{missing}（消融会漏掉这些因子）")
    extra = sorted(grouped - v2)
    if extra:
        issues.append(f"分组含 V2 之外的因子：{extra}")

    cand = set(FEATURES_CANDIDATES)
    overlap = sorted(cand & v2)
    if overlap:
        issues.append(f"候选因子已在 V2 中：{overlap}（候选必须与生产隔离）")
    cand_grouped = {n for g, names in CANDIDATE_GROUPS.items() for n in names}
    cand_missing = sorted(cand - cand_grouped)
    if cand_missing:
        issues.append(f"候选因子未归组：{cand_missing}")
    bad_group = sorted(cand_grouped - cand)
    if bad_group:
        issues.append(f"候选分组含未登记因子：{bad_group}")

    return {
        "n_registered": len(_SPECS),
        "sets": {"prod": len(FEATURES_PROD), "ext": len(FEATURES_EXT),
                 "v2": len(FEATURES_V2), "full": len(FEATURES_FULL),
                 "sel": len(FEATURES_SEL), "cand": len(FEATURES_CANDIDATES),
                 "research": len(FEATURES_RESEARCH), "alpha": len(FEATURES_ALPHA),
                 "watch": len(FEATURES_WATCH)},
        "groups": {g: len(v) for g, v in FACTOR_GROUPS.items()},
        "candidate_groups": {g: len(v) for g, v in CANDIDATE_GROUPS.items()},
        "missing_zero": sorted({s.name for s in _SPECS if s.missing == "zero"}),
        "issues": issues,
        "ok": not issues,
    }


def ensure_consistent() -> None:
    """训练入口调用：注册表不自洽就拒绝训练，避免静默产出不可解释的模型。"""
    problems = audit()["issues"]
    if problems:
        raise ValueError("因子注册表不一致：\n- " + "\n- ".join(problems))
