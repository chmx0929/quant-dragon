# -*- coding: utf-8 -*-
"""datahub.adapters —— 各数据通道的统一适配器。

| 适配器 | 通道 | 能否真实调用 | 备注 |
|:--|:--|:--|:--|
| `tushare_adapter.TushareAdapter` | Tushare Pro | ✅ 同步 | **主链路唯一数据源**；体检结果是真调用 |
| `mcp_adapters.*Adapter` | westock / ifind / tdx / caihui / alphapai / dzh / pandadata / efunds | ⚠️ 文件桥 | 体检是**声明式**，真实连通性由 Agent 复核 |
| `guojin_adapter.GuojinAdapter` | 国金证券（板块口径） | ⚠️ 文件桥 | 申万 HZ/HY 行业板块；**不支持概念板块**，只做板块层，不接选股 |

★ 2026-11-12：新增 `guojin` 通道。它补的是项目里唯一缺的一层 —— **板块**。
  此前所有 MCP 通道都是"消息/舆情"类，没有任何一条提供板块级行情、诊断或层级
  （同花顺概念没有父子结构，所以"题材属于哪个大行业"此前无法回答）。
  该通道的可用性判定以**本次真实调用**为准，见 `guojin_adapter` 模块 docstring 的探针表；
  未探针的能力一律不声明可用。


统一约定（`base.py`）
--------------------
- `probe()` 返回 `list[ChannelStatus]`，一个「通道 × 能力」一条；
- `fetch_*()` 返回 `list[Record]`（落盘与去重的唯一货币）；
- 判「可用」不能只看 `ok`，必须带**样例条数**：曾出现「授权正常、ok:true、业务返空」的情形。
"""
