# -*- coding: utf-8 -*-
"""datahub.adapters —— 各数据通道的统一适配器。

| 适配器 | 通道 | 能否真实调用 | 备注 |
|:--|:--|:--|:--|
| `tushare_adapter.TushareAdapter` | Tushare Pro | ✅ 同步 | **主链路唯一数据源**；体检结果是真调用 |
| `mcp_adapters.*Adapter` | westock / ifind / tdx / caihui / alphapai / dzh / pandadata / efunds | ⚠️ 文件桥 | 体检是**声明式**，真实连通性由 Agent 复核 |

统一约定（`base.py`）
--------------------
- `probe()` 返回 `list[ChannelStatus]`，一个「通道 × 能力」一条；
- `fetch_*()` 返回 `list[Record]`（落盘与去重的唯一货币）；
- 判「可用」不能只看 `ok`，必须带**样例条数**：曾出现「授权正常、ok:true、业务返空」的情形。
"""
