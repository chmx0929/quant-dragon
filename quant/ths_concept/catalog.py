# -*- coding: utf-8 -*-
"""同花顺指数目录（catalog）—— 用**官方字段**分类，不猜段位。

## 为什么需要这个模块（2026-10-13 实测暴露的缺陷）

`quant/limit_up/ths_index.py::find_ths_index` 原先：
1. **不区分交易所** ⇒ 港股 / 美股指数会击败 A 股候选。
   实测受害：「电气设备」命中 `871011.TI`（**HK**，31 只），
   「电子商务」命中 `875122.TI`（**HK**，27 只，且 **A 股无任何同名指数**）。
   后果：**用海外指数判断 A 股板块阶段**，且 871011 已停更于 2026-07-24 ⇒ 静默作废。
2. **段位优先级是自创的**（`_seg_rank` 把 871/861 归为 rank 1、861 归 rank 2），
   无官方依据，且 871/861/875/865 段**全部是海外指数**。

## 本模块的口径（全部来自 `pro.ths_index()` 实测）

`ths_index()` 字段：`ts_code, name, count, exchange, list_date, type`

- `exchange`：`A`(1666) / `US`(558) / `HK`(293)  ⇒ **必须过滤 `A`**
- `type`（官方，A 股口径下与段位严格对应）：

  | type | 段位 | 个数 | 语义 |
  |---|---|---|---|
  | `N` | 885(293) / 886(97) / 883(5) | 395 | **概念**（同花顺概念指数） |
  | `I` | 700(428) / 884(259) / 881(90) | 777 | 指数 / 行业 |
  | `S` | 883(105) / 864(4) / 991(1) | 110 | 特色指数 |
  | `TH` | 703(240) / 700(10) | 250 | 主题 |
  | `BB` / `R` / `ST` | 700 / 882 / 700 | 134 | 其他（板块 / 地域 / ST 类） |

- **段位优先序**（实测语义推导，非猜想）：
  `885/886`(概念) → `884`(概念,type=I) → `881`(行业/板块) → `883`(特色) → `703`(主题) → `700`(申万映射，名字多带 "(A股)" 后缀) → 其余
  依据：`881153.TI 房地产`(I/881, 88 只) 是同花顺板块；`700311/700370 ...(A股)` 是**申万映射的替代品**，
  名字里显式带 "(A股)"，说明它是「A 股口径的对应物」而非同花顺原生概念 ⇒ 应排最后（仅在无更好选择时用）。
"""
from __future__ import annotations

from dataclasses import dataclass, field

#: 允许参与题材匹配的官方 type
# ★ 2026-10-23 显式澄清（避免再误解「行业/地域已参与选股」）：
#   · `N`(概念 885/886/883) = **唯一真正进入选股 universe 的分类维度**（40 题材池）
#   · `I`(行业 881/884/700) = 允许匹配，但**只作中军旁证，未参与选股**
#   · `TH`(主题 703/700)    = 段位白名单里有、优先级 rank 4，但**未进回测题材池**
#   · `S`(特色 883/864/991) = 允许匹配，优先级低
#   · `BB`(板块/地域 882) / `R` / `ST` = **不允许**参与题材匹配（见下）
ALLOWED_TYPES: frozenset[str] = frozenset({"N", "I", "S", "TH"})

#: 段位优先序（数字越小越优先）。未列出的段位排最后。
SEG_PRIORITY: dict[str, int] = {
    "886": 0,   # 同花顺概念（type=N）
    "885": 0,   # 同花顺概念（type=N）
    "884": 1,   # 概念（type=I）
    "881": 2,   # 行业 / 板块（type=I）
    "883": 3,   # 特色（type=S/N）
    "703": 4,   # 主题（type=TH）
    "700": 5,   # 申万映射，名字多带 "(A股)" 后缀
    "882": 6,
    "864": 6,
    "991": 6,
    # ★ 2026-10-22 补登记（实测 ths_index 共 2517 条，以下四段合计 813 个此前落兜底）：
    #   865/875 = 细分概念（成分中位 9 / 13 只），**排在 885/886 之后**——
    #   目的是让它们有明确段位而非落到 SEG_PRIORITY_DEFAULT，同时**不改变现有绑定优先级**
    #   （如把 865 排在 885 之前会静默改写所有同名题材的绑定结果，需回测验证后才可动）。
    "865": 7,
    "875": 7,
    "861": 8,   # GICS 式行业（与申万 881/884 不同源）
    "871": 8,   # 另一套 GICS 式（含港），与 861 存在同名不同码
}
SEG_PRIORITY_DEFAULT = 9

#: type 的中文注记（仅标注实测可确认者，其余原样返回）
TYPE_NOTE: dict[str, str] = {
    "N": "概念",
    "I": "指数/行业",
    "S": "特色指数",
    "TH": "主题",
}

#: 表示「该指数是 A 股口径的替代品」的名字后缀（申万映射常用）
A_SHARE_SUFFIX = "(A股)"


@dataclass
class IndexRow:
    """同花顺指数目录里的一行（`ths_index` 的规范化结果）。

    只承载**分类事实**（交易所/type/段位），不做新鲜度判断 —— 那是 `resolve` 的职责。
    """

    ts_code: str
    name: str
    count: int
    exchange: str
    type: str
    list_date: str
    seg: str

    @property
    def seg_priority(self) -> int:
        """段位优先级（数值越小越优先）；未登记段位取默认值（排在已知段之后）。"""
        return SEG_PRIORITY.get(self.seg, SEG_PRIORITY_DEFAULT)

    @property
    def type_note(self) -> str:
        """`type` 的人话说明（N=概念 / I=行业 / …）；未登记则原样返回机器码。"""
        return TYPE_NOTE.get(self.type, self.type)

    @property
    def is_substitute(self) -> bool:
        """是否为「(A股)」这类申万映射替代品（口径非同花顺原生概念）。"""
        return A_SHARE_SUFFIX in self.name

    def to_dict(self) -> dict:
        """转 dict，并把两个派生属性（`seg_priority` / `type_note`）一并摊平。

        ★ 摊平是为了让报告直接展示优先级与类型说明，不必再 import 常量表。
        """
        return {
            "ts_code": self.ts_code, "name": self.name, "count": self.count,
            "exchange": self.exchange, "type": self.type, "seg": self.seg,
            "list_date": self.list_date, "seg_priority": self.seg_priority,
            "type_note": self.type_note, "is_substitute": self.is_substitute,
        }


@dataclass
class Catalog:
    """某一市场（默认 A 股）的指数目录快照。

    ★ `market="A"` 是**硬过滤**的结果，不是标签：目录里混进港股/美股指数
      （精确同名最危险，曾把 871011.TI 当成 A 股题材）会让后续全部判断失真。
    """

    rows: list[IndexRow] = field(default_factory=list)
    market: str = "A"
    source_rows: int = 0

    def find(self, keyword: str, *, substring: bool = True) -> list[IndexRow]:
        """按名称查指数：`substring=True` 时包含即命中，否则要求**完全同名**。

        返回顺序即目录顺序（已按 段位 → 名称 → 代码 确定性排序）。
        """
        kw = str(keyword or "").strip()
        if not kw:
            return []
        out = []
        for r in self.rows:
            if r.name == kw or (substring and kw in r.name):
                out.append(r)
        return out

    def by_code(self, ts_code: str) -> IndexRow | None:
        """按指数代码查行；查不到返回 None（不要用异常表达「没有」）。"""
        for r in self.rows:
            if r.ts_code == ts_code:
                return r
        return None


_CACHE: dict[str, Catalog] = {}


def load_catalog(pro, *, market: str = "A") -> Catalog:
    """加载同花顺指数目录（进程内缓存，避免重复 API 调用）。

    market="A" 时**只保留 A 股指数**，并只保留官方 type 在白名单内的条目。
    本函数**不落盘**（避免新增冻结产物类别，见纪律 30）。
    """
    key = str(market)
    if key in _CACHE:
        return _CACHE[key]

    df = pro.ths_index()
    df = df.copy()
    total = len(df)
    missing = [c for c in ("ts_code", "name", "count", "type", "exchange")
               if c not in df.columns]
    if missing:
        # ★ fail-loud：缺列说明数据源契约变了，**不得静默降级**成「假定全是 A 股」
        #   （那样会重新引入「用海外指数判 A 股」的 bug，只是更隐蔽）。
        raise ValueError(
            f"ths_index 缺少必需列 {missing}；实际列={list(df.columns)}。"
            f"请确认 tushare 接口契约与 quant/ths_concept/catalog.py 一致。")
    df["ts_code"] = df["ts_code"].astype(str)
    df["name"] = df["name"].astype(str)
    df["type"] = df["type"].astype(str)
    df["exchange"] = df["exchange"].astype(str)
    df["count"] = df["count"].fillna(0).astype(float)
    df["list_date"] = (df["list_date"].astype(str)
                       if "list_date" in df.columns else "")

    if market:
        df = df[df["exchange"] == market]
    df = df[df["type"].isin(ALLOWED_TYPES)]

    rows = [
        IndexRow(
            ts_code=r["ts_code"], name=r["name"], count=int(r["count"]),
            exchange=r["exchange"], type=r["type"], list_date=r["list_date"],
            seg=r["ts_code"][:3],
        )
        for _, r in df.iterrows()
    ]
    # 确定性排序（纪律 7：并列必须有唯一 tiebreak）
    rows.sort(key=lambda x: (x.seg_priority, x.name, x.ts_code))
    cat = Catalog(rows=rows, market=str(market), source_rows=total)
    _CACHE[key] = cat
    return cat


def clear_cache() -> None:
    """清空目录缓存（切换市场/换 token 后必须调用，否则还会用旧目录判 A 股归属）。"""
    _CACHE.clear()
