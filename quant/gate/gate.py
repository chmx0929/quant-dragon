# -*- coding: utf-8 -*-
"""事实闸门 —— 本地化的证据校验。

移植自 pd-team-evidence-gate 的核心思想，但适配本项目：
  · 所有"当前事实"必须带 evidence_id（可追溯到本轮的原始调用）
  · 数据缺口必须显式声明，不能静默用旧数据填充
  · 基准日必须经 trade_cal 确认

用途
----
任何产出"数据型结论"的模块，在输出前调用 `Gate.check()`，
不通过则拒绝出具结论（fail-closed）。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class Evidence:
    """一条可追溯的证据。"""
    evidence_id: str
    source: str                 # 通道名
    method: str                 # 接口名
    row_count: int
    queried_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    note: str = ""

    def to_dict(self) -> dict:
        """浅拷贝成 dict（供 `Gate.report()` 序列化证据清单）。"""
        return self.__dict__.copy()


@dataclass
class GateResult:
    """闸门判定结果：`passed=False` 时调用方**不得**出具结论（fail-closed）。

    `errors` 阻断产出，`warnings` 不阻断但必须随结论披露。
    """

    passed: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    evidence_count: int = 0

    def to_dict(self) -> dict:
        """浅拷贝成 dict（errors/warnings 列表仍为同一引用）。"""
        return self.__dict__.copy()


class Gate:
    """证据闸门：登记证据 → 声明缺口 → `check()` 判定能否出结论。"""

    def __init__(self):
        """初始化空闸门（无证据、无缺口 ⇒ `check()` 会因证据不足而阻断）。"""
        self.evidence: list[Evidence] = []
        self.gaps: list[str] = []

    # ---------------- 登记 ----------------
    def add(self, source: str, method: str, row_count: int, note: str = "") -> str:
        """登记一条证据，返回 `evidence_id`（`E001` 递增，供结论引用回指）。

        ★ `row_count` 要填**本次真实返回行数**：0 行本身不是错误，但必须配 `note`
          说明原因（无权限/当日未发布/确实为空），否则 `check()` 只给 warning。
        """
        eid = f"E{len(self.evidence) + 1:03d}"
        self.evidence.append(Evidence(eid, source, method, row_count, note=note))
        return eid

    def add_gap(self, desc: str) -> None:
        """显式声明数据缺口（不是错误，但必须披露）。"""
        self.gaps.append(desc)

    # ---------------- 校验 ----------------
    def check(self, base_date: str, base_date_verified_by: str,
              require_evidence: int = 1) -> GateResult:
        """四条判据：基准日经 trade_cal、证据条数达标、零行须有说明、缺口须披露。

        只有前两条产生 **errors**（阻断）；后两条只产生 warnings（照发但要标注）。
        ★ 第 1 条是硬约束：`get_last_trade_date` 之类的接口在盘中会返回**未收盘**的
          日期，用它当基准日会让「当日数据不存在」被误判成「数据缺失」。
        """
        errors: list[str] = []
        warnings: list[str] = []

        # 1. 基准日必须被 trade_cal 验证过
        if base_date_verified_by != "trade_cal":
            errors.append(
                f"基准日 {base_date} 未经 trade_cal 验证（来源={base_date_verified_by}）"
                "—— 严禁使用 get_last_trade_date 作为基准日")

        # 2. 证据数量
        if len(self.evidence) < require_evidence:
            errors.append(f"证据不足：需≥{require_evidence} 条，实有 {len(self.evidence)} 条")

        # 3. 零行证据必须声明
        for e in self.evidence:
            if e.row_count == 0 and not e.note:
                warnings.append(f"{e.evidence_id}({e.source}.{e.method}) 返回 0 行且无说明")

        # 4. 数据缺口必须披露
        if self.gaps:
            warnings.append(f"存在 {len(self.gaps)} 项数据缺口，结论需标注不确定性")

        return GateResult(
            passed=not errors,
            errors=errors,
            warnings=warnings,
            evidence_count=len(self.evidence),
        )

    def report(self, base_date: str, base_date_verified_by: str = "trade_cal") -> dict:
        """生成可落盘的闸门报告（判定 + 全量证据 + 缺口），`final_allowed` 即放行标志。"""
        r = self.check(base_date, base_date_verified_by)
        return {
            "base_date": base_date,
            "final_allowed": r.passed,
            **r.to_dict(),
            "evidence": [e.to_dict() for e in self.evidence],
            "data_gaps": self.gaps,
        }


if __name__ == "__main__":
    import json
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    g = Gate()
    g.add("tushare", "limit_list_d", 57, "涨停明细")
    g.add("tushare", "kpl_list", 65, "题材标签")
    g.add_gap("北向持股 get_hsgt_hold 返回空")
    print(json.dumps(g.report("20260929"), ensure_ascii=False, indent=2))
