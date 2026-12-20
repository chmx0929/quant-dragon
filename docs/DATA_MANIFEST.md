# 数据清单

正式数据与模拟研究分开保管。使用 [doctor、audit 与 replay](A21337_PRODUCTION.md)核对完整性。清理空间时先核实具体文件的用途，不能按修改日期猜测是否仍在使用。

| 路径 | 用途和约束 |
|---|---|
| `config/a21337_gh45.py` | GH45 现行规则、指纹、交接日及首次计划摘要。新版本生效只认本文件和统一入口 |
| `config/a21337.py` | 旧版冻结配置。v4 参数指纹、版本边界、v3 交接、v4 首跑及原漏斗旁证摘要与风险起点 |
| `config/a21337_data/` | 业务命名表、初始风险、旧案及人工核验。原始摘要固定，禁止用研究结论替换 |
| `config/feishu_projects.json` | 工作簿路由。Tushare 和飞书凭据由本机环境读取，不写进文档、回测结果和错误信息 |
| `data/live/a21337/` | 原始 v1 桥接计划、17 日 v3 原件和独立的 v4 首跑计划、18 日 v4 晨核和日结。保留旧链原貌 |
| `data/live/a21337/gh45/` | 18 日首跑计划，21 日起的正式 `plan_`、`morning_` 与可申报 `dispatch_` 档案。`.pending` 不具有效力 |
| `data/a21337/` | 日历、交易日行情、价格上下限、停牌、复权、风险材料、竞价证据、日终清单及进程锁。不能覆盖已锁定输入 |
| `data/a21337/snapshot/20261217/` | 原行情清单与原晨核按 v3 时点保存。v4 首跑复算使用同目录 `groups_v4.json`、`screen_v4.json` 和 `funnel_v4.json`，禁止用 v3 同名旧证明替代 |
| `data/a21337/snapshot/20261218/` | 18 日 v4 主档、行情清单及风险和竞价证据。GH45 首跑指向原清单，独立封存同群、风险和指数证据 |
| `data/a21337/quotes/` | 预热与后续行情，首跑共 285 日。校验原始文件摘要，不能人工重拉覆盖 |
| `data/a21337/gh45/seed/` | `source.json` 为首次行情、日历、早期退市主档、上证指数、解禁和涨跌停底稿，`warm.json` 为市场历史和首名活跃度。首跑计划锁定两份摘要。追加的 `eligibility.json` 包含 22 只相关股票的更名时点和 60 日修正观察，独立绑定原计划及底稿，供 21 日起承接 |
| `data/a21337/gh45/evidence/YYYYMMDD/` | `groups.json`、`screen.json`、`index.json` 随当日计划交叉核验 |
| `data/a21337/gh45/morning/` | 有买入计划或待卖时保留晨核原始资料。空仓无单不创建行情材料 |
| `data/a21337/notices/`、`data/a21337/gh45/notices/` | 16、17 日已有历史公告缓存沿用。21 日起重新查询 18 日及之后公告时，结果存入 GH45 的滚动缓存。已封存晨核和收盘按各自原件回放 |
| `data/minute/`、`data/daily/`、`data/alt/`、`data/backtest/` 等 | 历史数据与独立面板缓存。部分文件启用 NTFS 无损压缩，路径和解码方式不变 |
| `artifacts/` 与 `tmp/pdfs/` | 历史原始公告、来源数据、审计输入及摘要。不参加正式日切 |
| `research/selection_lab/` | 早期数据和业务映射。独立插件仍有本地引用，禁止整目录清空 |
| `reports/` | 旧已发布记录、指纹及需要保留的追溯资料，不作为新的选股入口 |
| `tests/fixtures/bridge/`、`tests/gh45/` 与 `tests/release/` | 临时测试使用的交接副本及冻结回放数据。禁止复制回正式档案 |

[行情读取](../online/a21337/provider.py) · [风险过滤](../online/a21337/risk.py) · [跨日快照](../online/a21337/snapshot.py) · [空间清理](ARTIFACTS.md)
