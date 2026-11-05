# -*- coding: utf-8 -*-
"""股票 ↔ 同花顺概念 双向索引（一票多标签）。

## 实测事实（2026-10-13）

- `ths_member(ts_code=...)` 字段只有 **3 个**：`ts_code / con_code / con_name`
  ⇒ **没有 `in_date` / `out_date`** ⇒ **无 point-in-time 能力**（纪律 16）。
  ⚠️ 因此任何用它构造的「历史某日某股属于哪些概念」都是**当前快照的回溯**，
  存在前视偏差。回测结论必须照纪律 16 降级为**相对结论**。
- **一票多标签是常态**：抽样 200 个概念段（885/886/881/884）覆盖 5573 只 A 股，
  **每只票平均 7.9 个标签、中位 7 个、最多 37 个，只有 2.3% 的票只挂 1 个概念**。
  ⇒ 「一只股票属于多个题材」不是例外而是主流，**单标签假设会系统性漏掉题材归属**。

## 本模块的定位

**只读信息层**：提供「某股属于哪些概念」「某概念含哪些股」「两股共现几个概念」。

★ **仍未接选股主链路**，原因与「策略冻结期」无关（纪律 29：冻结期已于 2026-10-13 取消）：

1. 它构造的是**成分级多标签**（一股 → 概念集合），把它接进选股 = 改**路由键** + 改
   候选宇宙 ⇒ 属策略侧口径改动，须先回测证明正增量（纪律 17/18）。
2. 它的数据源 `ths_member` **无 PIT**（见上）⇒ 直接拿它回测会引入前视偏差（纪律 16）。

⇒ 本轮用户指示的「一股可以多个题材」是**在 `kpl_list.theme` 这一侧**落地的
  （`engine/theme_pick.py::_ladder_themes` 展开复合题材名），**不经过本 registry**；
  registry 的用途仍是「研究 / 诊断」，接入主链路须先补 PIT 或先回测。
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from quant.ths_concept.catalog import Catalog, load_catalog

#: 建全量索引时的概念数上限（防止一次打爆 API 配额）
DEFAULT_BUILD_LIMIT = 400


@dataclass
class ConceptRegistry:
    """股票 ↔ 概念 的双向索引。成分按概念**惰性**拉取并缓存。"""

    market: str = "A"
    catalog: Catalog | None = None
    members: dict[str, list[str]] = field(default_factory=dict)   # ths_code -> [con_code]
    names: dict[str, str] = field(default_factory=dict)           # con_code -> con_name
    reverse: dict[str, set[str]] = field(default_factory=dict)    # con_code -> {ths_code}
    api_calls: int = 0
    failures: dict[str, str] = field(default_factory=dict)

    # ---------- 内部 ----------
    def _cat(self, pro) -> Catalog:
        """惰性加载（并缓存）指数目录 —— 一次构建内多处查询共用同一份。"""
        if self.catalog is None:
            self.catalog = load_catalog(pro, market=self.market)
        return self.catalog

    def load(self, pro, ths_code: str) -> list[str]:
        """拉取某概念成分（进程内缓存）。"""
        if ths_code in self.members:
            return self.members[ths_code]
        try:
            df = pro.ths_member(ts_code=ths_code)
            self.api_calls += 1
            cons = [str(c) for c in df["con_code"]]
            if "con_name" in df.columns:
                for c, n in zip(df["con_code"].astype(str), df["con_name"].astype(str)):
                    self.names.setdefault(c, n)
        except Exception as e:  # noqa: BLE001
            self.failures[ths_code] = f"{type(e).__name__}: {e}"
            cons = []
        self.members[ths_code] = cons
        for c in cons:
            self.reverse.setdefault(c, set()).add(ths_code)
        return cons

    # ---------- 对外 ----------
    def build(self, pro, *, limit: int = DEFAULT_BUILD_LIMIT,
              only_types: set[str] | None = None) -> int:
        """批量建索引（研究用；日常勿全量调用）。返回成功建立的概念数。"""
        cat = self._cat(pro)
        rows = cat.rows
        if only_types:
            rows = [r for r in rows if r.type in only_types]
        ok = 0
        for r in rows[:limit]:
            if self.load(pro, r.ts_code):
                ok += 1
        return ok

    def labels_of(self, code: str) -> list[dict]:
        """某股所属的全部概念（一票多标签）。"""
        out = []
        for ths_code in sorted(self.reverse.get(code, set())):
            row = self.catalog.by_code(ths_code) if self.catalog else None
            out.append({
                "ths_code": ths_code,
                "concept": row.name if row else self.names.get(code, "?"),
                "type": row.type if row else "?",
                "seg": row.seg if row else "?",
                "count": row.count if row else 0,
            })
        return out

    def concepts_of(self, code: str) -> set[str]:
        """某只票所属的全部概念代码（一票多标签；未收录返回空集）。

        ★ 空集有两种含义：该票没有标签，或索引还没 load 到它 —— 调用方须自行区分。
        """
        return set(self.reverse.get(code, set()))

    def overlap(self, code_a: str, code_b: str) -> set[str]:
        """两股共现的概念集合（多标签的实用查询）。"""
        return self.concepts_of(code_a) & self.concepts_of(code_b)

    def stats(self) -> dict:
        """索引体检：股票数 / 概念数 / 平均标签数 + 标签分布（多标签密度的证据）。

        ★ 这些数字是「一股多题材」策略的现实约束：平均标签数越高，
          「只按一个题材选股」越容易撞票，去重逻辑就越关键。
        """
        counts = Counter(len(v) for v in self.reverse.values())
        n = len(self.reverse)
        if not n:
            return {"n_stocks": 0, "n_concepts": len(self.members)}
        vals = sorted((len(v) for v in self.reverse.values()), reverse=True)
        return {
            "n_stocks": n,
            "n_concepts": len(self.members),
            "avg_labels": round(sum(vals) / n, 2),
            "max_labels": vals[0],
            "median_labels": vals[n // 2],
            "only_one_label_pct": round(100 * counts[1] / n, 1),
            "api_calls": self.api_calls,
            "failures": len(self.failures),
        }
