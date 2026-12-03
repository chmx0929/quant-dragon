# Tushare MCP 辅助接入（2026-11-15）

## 官方托管 MCP

Tushare 官方提供 MCP Server：

- 文档：https://tushare.pro/document/1?doc_id=463
- 托管端点：https://api.tushare.pro/mcp/?token=...
- 本地包：@tushare/mcp（npx @tushare/mcp --stdio）

用户提供的托管端点已实测：

- initialize：HTTP 200
- tools/list：282 个工具
- tools/call daily：成功返回 000001.SZ 日线
- 注意：托管端点不是 sdk_call，而是一个 API 一个工具，如 daily、moneyflow、stk_factor_pro

## 当前 DSH 的位置

当前 DSH 会话没有内置 MCP 客户端工具；主数据路径仍是 Python tushare SDK。

为此增加了辅助客户端：

scripts/tushare_mcp_client.py

- 从环境变量 TUSHARE_MCP_URL 或 ~/.dsh/secrets/tushare_mcp_url.txt 读取地址
- 不打印 token
- --list 列出 282 个工具
- --api daily --params ... 直接调用

示例：

python scripts/tushare_mcp_client.py --list
python scripts/tushare_mcp_client.py --api daily --params '{"ts_code":"000001.SZ","start_date":"20261110","end_date":"20261113"}'

## 定位

- 主：Python tushare SDK（断点、缓存、字段裁剪、额度管理）
- 辅：MCP（外部 AI 工具/临时查询/协议验证）
- MCP 不绕过 Tushare 1000 次/天限制

## 安全

- token 只保存在 C:/Users/chmx0/.dsh/secrets/tushare_mcp_url.txt
- 文件 ACL 已限制为当前用户/管理员/SYSTEM
- 不要把该文件提交到仓库
- 如担心 token 已在聊天中暴露，可在 Tushare 重置
