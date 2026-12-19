# 数据清单

正式数据与模拟研究分开保管。使用 [doctor、audit 与 replay](A21337_PRODUCTION.md)核对完整性。清理空间时先核实具体文件的用途，不能按修改日期猜测是否仍在使用。

| 路径 | 用途和约束 |
|---|---|
| `config/a21337.py` | v4 参数指纹、版本边界、v3 交接、v4 首跑及原漏斗旁证摘要与风险起点 |
| `config/a21337_data/` | 业务命名表、初始风险、旧案及人工核验。原始摘要固定，禁止用研究结论替换 |
| `config/feishu_projects.json` | 工作簿路由。Tushare 和飞书凭据由本机环境读取，不写进文档、回测结果和错误信息 |
| `data/live/a21337/` | 原始 v1 桥接计划、17 日 v3 原件和独立的 v4 首跑计划、18 日起的 v4 计划、晨核及可申报晨核的回读凭据 |
| `data/a21337/` | 日历、交易日行情、价格上下限、停牌、复权、风险材料、竞价证据、日终清单及进程锁。不能覆盖已锁定输入 |
| `data/a21337/snapshot/20261217/` | 原行情清单与原晨核按 v3 时点保存。v4 首跑复算使用同目录 `groups_v4.json`、`screen_v4.json` 和 `funnel_v4.json`，禁止用 v3 同名旧证明替代 |
| `data/minute/`、`data/daily/`、`data/alt/`、`data/backtest/` 等 | 历史数据与独立面板缓存。部分文件启用 NTFS 无损压缩，路径和解码方式不变 |
| `artifacts/` 与 `tmp/pdfs/` | 历史原始公告、来源数据、审计输入及摘要。不参加正式日切 |
| `research/selection_lab/` | 早期数据和业务映射。独立插件仍有本地引用，禁止整目录清空 |
| `reports/` | 旧已发布记录、指纹及需要保留的追溯资料，不作为新的选股入口 |
| `tests/fixtures/bridge/` 与 `tests/release/` | 临时测试使用的交接副本及冻结回放数据。禁止复制回正式档案 |

[行情读取](../online/a21337/provider.py) · [风险过滤](../online/a21337/risk.py) · [跨日快照](../online/a21337/snapshot.py) · [空间清理](ARTIFACTS.md)
