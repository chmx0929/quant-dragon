# 多 Worker 并行研究框架（2026-11-08）

> 回应“多个 Agent、多个环节一起优化”。核心原则：**环节独立、产物独立、互不写同一文件**；
> 全量回测仍串行（抢 CPU/磁盘），并行的是「数据准备、代码实现、单测、探针」。

## 一、为什么不是“所有环节同时跑回测”

- 每组全量回测约 8.5 分钟、峰值内存 5–15GB、读 677MB 行情 + 981MB 技术面板；
- 4 个回测并行会互相争抢磁盘与 CPU，实测总时长反而更长；
- 所以并行放在**回测之前**：各环节把数据/代码/单测准备好，回测由主进程串行消费。

## 二、当前 3 个 Worker（2026-11-08 首批）

| Worker | 环节 | 交付文件 | 状态 |
|---|---|---|---|
| `universe-worker` | Universe | `research/institutional/workers/universe_quality.py` + `artifacts/workers/universe_quality.json` | ✅ 完成 |
| `alpha-worker` | Alpha / 数据 | `artifacts/workers/alpha_probe.json` | ✅ 完成（md 未生成） |
| `portfolio-worker` | Portfolio | `research/institutional/workers/portfolio_opt.py` + 自测输出 | ✅ 完成 |

### 首批结果（2026-11-08）

**Universe 质量分（Piotroski 近似）**
- 覆盖 6,672 只、82,474 条报告期记录，失败 0；PIT 自检 142 组，越界 0；
- 字段填充率 98%+（ROA 98.3%、负债率 99.9%、毛利率 98.1%）；
- 分数分布（最新一期截面）：≥6 分 **2,492 只（37.4%）**；按交易日逐日算的平均通过率为 31.1%
  （两者口径不同：前者是最新一期截面，后者含 2023-2024 覆盖爬坡与季节性低谷）；
- **有季节性**：4 月年报/一季报密集期 39–45%，8–9 月中报后 26%；
- **接入建议**：用当日**横截面分位 top 30–40%**，不要用固定 6 分阈值；
- 两个数据坑：银行/券商 ROA 全为 None（回落 `roa_yearly`）；「OCF>净利润」用
  `ocfps>eps` 近似（与绝对口径抽样一致率 95.2%）。

**Alpha 新数据探针（6 个接口全部可用，无权限问题）**
- `report_rc`（券商盈利预测）：2022-01-04~2026-11-06 全区间，单票 1,654–4,861 行，21 字段；
  `eps/pe/roe` 较完整，`tp/rating/np` 缺失 60–80%。**唯一真正的新信息维度**。
- `moneyflow_hsgt`（北向）：**1,137 天全覆盖**，但 2024-08-19 换口径
  （之前=净买入、之后=成交额），**不可跨断点当同一因子**；单次查询上限 300 行，按年切块。
- `index_global`：SPX/IXIC/DJI/KS11/HSI/N225 均 1,184–1,218 天，全覆盖；
  只能 `shift(1)` 做隔夜情绪 regime。
- `fut_daily`：AU.SHF / SC.INE / CU.SHF / IF.CFX / I.DCE 各 1,172 天，**零缺口**；
  原油是 `SC.INE`（不是 SC.IFE）。可做黄金股/有色/石化/钢铁煤炭的传导因子。
- `forecast_vip` / `express_vip`：可用，但**区间查询会静默截断**，必须按 period 逐季拉。
- 加分接口：`broker_recommend`（券商月度金股 2022-2025，可做一致预期强度）、
  `stk_surv`（机构调研）、`hm_detail`（游资）、`moneyflow_ind_dc`（行业资金流）、
  `stk_holdernumber`（股东户数）。

**两个必须写进代码的坑**：
1. `report_rc` 的 `trade_date=` 被静默忽略，返回最新 5000 行；只能用
   `report_date` 或 `ts_code + start_date/end_date`。
2. `forecast_vip` / `express_vip` 的区间查询静默截断（forecast 只回 6500 行且起点被推到
   2025-07-15；express 截在 5000 行丢掉 2022 年），必须按 period 逐季拉。

**最值得先接**：`report_rc` 的 6 个因子（FY1 EPS 30/90 日修正动量、覆盖广度、
预测分歧度、目标价空间、评级迁移、首次覆盖），时点用 `report_date`、T+1 开盘建仓。

**Portfolio 优化器原型（最终版：主场景通过）**
- `research/institutional/workers/portfolio_opt.py`，880 行；接口
  `optimize_portfolio(alpha, cov, industry, w0=None, cfg=PortfolioConfig())`；
- **场景 1（20 只/5 行业/随机 w0）SLSQP status=0 正常收敛**，约束独立复核全 PASS：
  单票最大 0.1807、行业 ≤0.30、L1 换手 **0.5000 顶格**；
- 关键实现：L1 换手不用辅助变量（会卡 status=8），改为**买卖分解** `w=w0+b−s`，
  约束数从 2n+1 降到 3；前置 `linprog/highs` 可行性修复 + 多起点 SLSQP；
  最优性用 8 个 LP 顶点起点 + 网格暴力交叉验证（目标值一致到 1e-14）；
- 不可行场景（3 行业×0.30<1、w0 单票 0.9、n=3×0.20<1）**正确识别并回退等权**，
  原因写入 `fallback_reason`；
- 已知限制：边界最优时仍可能报 status=8（解可行则接受，需外部核对）；
  未接真实 alpha/协方差、未跑回测；>200 只规模未测。

### 职责边界（写死，避免冲突）

- 每个 worker **只创建自己的文件**，不改 原研究主文件（现存于 `research/institutional/institutional_model.py`）；
- 不跑全量回测（>2 分钟）；
- 不静默吞异常；
- 完成后回传「做了什么、验证结果、已知限制」，由主 Agent 汇总并决定是否接入主流程。

## 三、后续 Worker 队列

| Worker | 环节 | 任务 | 依赖 |
|---|---|---|---|
| `validation-worker` | Validation | 3 seed 稳健性 + 参数扰动（±20%） | 无 |
| `synthesis-worker` | Synthesis | 新增 ExtraTrees / 线性分位数模型，过同一闸门 | 无 |
| `regime-worker` | Alpha/Portfolio | 用北向/外盘/商品构造 regime 状态变量 | `alpha-worker` 的探针结果 |
| `label-worker` | Alpha | 5/10 日标签重算 + 多任务 | 无 |
| `universe-worker-2` | Universe | 把质量分接入 `--screen quality` | 首批结果 |

## 四、运行方式

- **并行启动**：主 Agent 用 `Agent` 工具同时 spawn 多个 worker（各自 `name` 唯一、`run_in_background: true`）；
- **单独复跑**：`E:/anaconda3/python.exe research/institutional/workers/<name>.py`；
- **结果汇总**：`artifacts/workers/*.json`，主 Agent 读后决定是否进主流程；
- **不自动上线**：worker 产出必须经过一次主流程回测对比，才可能替换线上。

## 五、24 小时的真实边界

- Worker 是**一次性任务**，不是常驻进程；会话结束可能被回收；
- 真正的 24h 需要宿主（Windows 服务 / 常开机器 / 计划任务），这与“不要定时任务”冲突；
- 当前能做到的是：**一次对话内并行多个环节 + 断点续跑**，把「一次只做一个方向」变成「一次推进多个方向」。

---

**风险提示：以上内容仅供研究参考，不构成投资建议。市场有风险，投资需谨慎。**
