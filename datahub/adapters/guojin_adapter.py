# -*- coding: utf-8 -*-
"""国金证券 —— 板块（申万行业）通道适配器（2026-11-12 新增）。

## 通道定位

项目原有 MCP 通道全部是**消息/舆情**类（快讯、公告、研报、RAG），
没有一条提供"板块"这一层的数据。国金通道补的正是这一层，且口径独立于同花顺：

| 能力 | 国金工具 | 返回什么 | 与项目现有能力的差别 |
|---|---|---|---|
| `block_core`     | `block_core_stocks`      | 板块核心个股 + 公司简介 | 项目只有"成分股"名单，没有"核心个股"排序口径 |
| `block_diagnosis`| `block_analysis_data`    | 22 个字段的板块诊断（行情/财务/资金/技术/估值/研报） | 项目没有板块级财务与技术指标 |
| `block_signal`   | `block_signal_report`    | 分时异动 + 龙头 Top1~3 + **一级/二级 + 父板块** | 项目拿不到层级关系（同花顺概念无父子结构） |
| `block_ranking`  | `block_ranking`          | 板块排行（3/5/10 日涨幅、热榜分数、额能） | 项目只有"涨停家数"一个热度口径 |
| `block_highlight`| `block_investment_highlight` | 板块亮点（行情/财务/技术/估值/利好研报） | 同上 |

★ 覆盖边界：`block_analysis_data` / `block_investment_highlight` / `block_core_stocks`
  的**板块代码只接受申万一级(HZ)/二级(HY)**，概念板块(GN) 不支持；
  白名单见 `data/sector/block_whitelist_<vintage>.json`（162 条，全部是申万行业）。

★ 用户口径（2026-11-12）：**层级关系本期不需要**。因此 `block_signal_report` 的价值
  只剩「分时异动 + 龙头 Top1~3」，`level` / `parentBlock` 字段留作不取；
  同样地，`quant/sector` 侧也不再为「题材挂到大行业」投入工期。

## 本次业务探针（2026-11-12 19:50 前后，A 股收盘后）

判可用性只认"此刻能否拿到数据"，不认"文档里写了"（README 纪律 7）。本次实测：

| 能力 | 结果 | 证据 |
|---|---|---|
| `block_core`      | ✅ 可用 | `block_core_stocks(HY0024.BK)` → `code=0`，5 条（含代码/名称/最新价/涨跌幅/公司简介） |
| `block_diagnosis` | ✅ 可用 | `block_analysis_data(HY0024.BK)` → `code=0`，**22/22 字段齐备**且 `quote` 非空；含 `blockHotType=["近日大涨"]` |
| `realtime`        | ✅ 可用 | `stock_realtime(000001.SZ)` → `code=0`，1 条，含 VWAP/主力净流入/20 日均额 |
| `block_ranking`   | ❌ 无样例 | **5 次**调用（市场主线/短期热点/近日大涨 × 概念/行业，含 `date` 两种写法）均 `code=0` + `result=[]` |
| `block_signal`    | ⚠️ 未探针 | 本次会话**未调用**；文档口径含分时异动 + 龙头 Top1~3 + 一级/二级 + 父板块 |
| `block_highlight` | ⚠️ 未探针 | 同上；与诊断同源字段（行情/财务/技术/估值/利好研报） |

⇒ 因此 `probe()` 里前三项 `ok=True`；`block_ranking` 与两项未探针能力 `ok=False`
  并写明原因。这不是"通道坏了"，而是"本次没有证据" —— 两者在报告里必须区分。

## 板块"热度"从哪来（容易搞错，单独写一段）

- ✅ **热度标签**在**诊断接口**里：`block_analysis_data.result.blockHotType`，
  取值固定三档 `市场主线 / 短期热点 / 近日大涨`（半导体 2026-11-12 实测为 `["近日大涨"]`）。
  这是能直接落地的"板块当前处在什么热度档"。
- ❌ **热度榜单**在 `block_ranking`：文档口径含 `SecHotScore`（热榜分数）、
  `AmountFactor`（额能）、3/5/10 日涨跌幅，但本次 5 次调用全空 ⇒ **榜单形态拿不到**。
- ⚠️ 不要把 `hot_news`（热点资讯列表）当成板块热度：它是资讯侧热度，不含板块口径。

## 取数方式

Python 进程无法直接调 MCP，统一走 `datahub.adapters.mcp_adapters` 的**文件桥**：
`request()` 登记 → Agent 用 MCP 真正调用 → 把归一结果写回 → `collect()` 回收。
`scripts/fetch_guojin_sector.py` 是这条桥的 CLI 入口，负责落盘与口径留痕。

★ 桥是异步的：`collect()` 拿不到结果时返回 `[]`，与本通道"确实没有数据"
  在返回值上**无法区分**。要判接口挂了必须看 `probe()` 或直接查
  `logs/mcp_queue/` 的回收结果。
"""
from __future__ import annotations

from .base import BaseAdapter, ChannelStatus, Record


def _bridge():
    """延迟导入文件桥（`request`/`collect`）。

    ★ 必须延迟：`mcp_adapters` 在模块末尾注册本适配器（`ALL_ADAPTERS`），
      若在顶层 `from .mcp_adapters import ...` 就会形成循环导入，
      第一次 import 时 `request` 尚未定义（ImportError: 部分初始化的模块）。
    """
    from .mcp_adapters import collect, request
    return request, collect


#: 板块代码前缀 → 级别（HZ 申万一级 / HY 申万二级 / GN 概念）
_LEVEL_BY_PREFIX = {"HZ": "一级", "HY": "二级", "GN": "概念"}


def _block_level(code: str) -> str:
    """由板块代码前缀判级别（无法识别返回空串，不猜）。"""
    return _LEVEL_BY_PREFIX.get(str(code or "").split(".")[0][:2].upper(), "")


class GuojinAdapter(BaseAdapter):
    """国金证券板块通道 —— 申万行业口径的板块行情/诊断/核心个股/异动。"""

    name = "guojin"

    # ---------------- 体检 ----------------
    def probe(self) -> list[ChannelStatus]:
        """声明式体检（依据 2026-11-12 19:50 的**真实调用**结果，见模块 docstring）。

        ★ `ok=True` 的两项都带 `sample_count > 0`；
          `ok=False` 的四项分别写"无样例"与"未探针"，不可混为一谈。
        """
        return [
            ChannelStatus(
                self.name, "block_core", True, 0, 5,
                note="block_core_stocks(HY0024.BK) 实测 5 条；仅申万 HY/HZ 板块，概念 GN 不支持",
            ),
            ChannelStatus(
                self.name, "realtime", True, 0, 1,
                note="stock_realtime(000001.SZ) 实测 1 条；快照级（VWAP/主力净流入/20 日均额），"
                     "**不含逐笔与委托队列**",
            ),
            ChannelStatus(
                self.name, "block_diagnosis", True, 0, 1,
                note="block_analysis_data(HY0024.BK) 实测 22/22 字段齐备；"
                     "含 blockHotType 热度标签（市场主线/短期热点/近日大涨）+ 财务/技术/估值分位/研报；"
                     "仅申万 HY/HZ，概念 GN 不支持",
            ),
            ChannelStatus(
                self.name, "block_ranking", False, 0, 0,
                error="5 次调用均返回空数组（code=0），未取得样例",
                note="能力存在：block_ranking(module∈{市场主线,短期热点,近日大涨}, types)，"
                     "文档口径含 SecHotScore 热榜分数；本次未取到榜单",
            ),
            ChannelStatus(
                self.name, "block_signal", False, 0, 0,
                error="本次未做业务探针",
                note="能力存在：block_signal_report 分时异动 + 龙头 Top1~3 + 一级/二级 + 父板块",
            ),
            ChannelStatus(
                self.name, "block_highlight", False, 0, 0,
                error="本次未做业务探针",
                note="能力存在：block_investment_highlight 行情/财务/技术/估值/利好研报",
            ),
        ]

    # ---------------- 取数（文件桥） ----------------
    def fetch_block_core(self, gj_code: str, **kw) -> list[Record]:
        """取板块核心个股（`gj_code` 用国金格式，如 HY0024.BK）。

        归一为 `Record`：`title`=股票名，`raw_id`=证券代码，`extra` 保留涨跌幅与简介。
        """
        request, collect = _bridge()
        rid = request(self.name, "block_core_stocks", {"code": gj_code},
                      purpose=f"{gj_code} 板块核心个股")
        res = collect(rid)
        if not res:
            return []
        out: list[Record] = []
        for r in (res.get("result") or []):
            out.append(Record(
                title=str(r.get("Name") or ""),
                content=str(r.get("companyIntroduction") or ""),
                source=self.name, category="hot",
                raw_id=str(r.get("Code") or ""),
                extra={"last": r.get("Last"), "pct": r.get("PercentChange"),
                       "gj_code": gj_code, "level": _block_level(gj_code)},
            ))
        return out

    def fetch_block_ranking(self, module: str, types: str,
                            date: str | None = None, **kw) -> list[Record]:
        """取板块排行（`module` 仅三值：市场主线/短期热点/近日大涨）。

        ★ 2026-11-12 实测该接口返回空数组；本方法照实返回 `[]`，
          不补造榜单，也不回退到其他数据源（项目纪律：输入为空不得用样例兜底）。
        """
        request, collect = _bridge()
        params: dict = {"module": module, "types": types}
        if date:
            params["date"] = date
        rid = request(self.name, "block_ranking", params,
                      purpose=f"板块排行·{module}/{types}")
        res = collect(rid)
        if not res:
            return []
        out: list[Record] = []
        for r in (res.get("result") or []):
            out.append(Record(
                title=str(r.get("Name") or ""),
                source=self.name, category="hot",
                raw_id=str(r.get("Code") or ""),
                extra={k: r.get(k) for k in (
                    "PercentChange", "PercentChange_3d", "PercentChange_5d",
                    "PercentChange_10d", "SecHotScore", "AmountFactor",
                    "GJType", "ETFCode", "ETFName", "ETFPercentChange")},
            ))
        return out

    def fetch_block_diagnosis(self, gj_code: str, **kw) -> dict:
        """取板块诊断原始 result（22 字段，含行情/K线/财务/资金/技术/估值/研报）。

        返回 `{}` 表示桥未回收或调用失败 —— **不得**当成"该板块无诊断数据"，
        需结合 `logs/mcp_queue/<rid>.result.json` 的 `error` 判断。

        `param_tob` 是国金渠道标识，非 TOB 场景传空串；此处**不编造**任何身份/令牌。
        """
        request, collect = _bridge()
        rid = request(self.name, "block_analysis_data",
                      {"code": gj_code, "param_tob": ""},
                      purpose=f"{gj_code} 板块诊断")
        res = collect(rid)
        if not res:
            return {}
        return res.get("result") or {}

    def fetch_block_signal(self, gj_code: str, **kw) -> dict:
        """取板块异动原始 result（分时异动 + 龙头 Top1~3 + 板块级别/父板块）。"""
        request, collect = _bridge()
        rid = request(self.name, "block_signal_report",
                      {"code": gj_code, "param_tob": ""},
                      purpose=f"{gj_code} 板块异动")
        res = collect(rid)
        if not res:
            return {}
        return res.get("result") or {}
