> ⚠ **该文档描述的系统已于 2026-12-01 删除**（归档：`archive/old_quant_system_20261201/`）。
> 当前线上方案见 [`docs/V7_STRATEGY.md`](V7_STRATEGY.md)。以下内容仅作历史参考。

# quant-dragon 每日选股与推送系统 · 运行手册

> 交付口径：本系统是对**现有已验证生产链路**的运营封装，不是另写一套演示策略。
> 选股、回测、风控与台账的唯一实现仍在 `engine/pick.py`、`scripts/build_playbook.py`、
> `quant/backtest/`、`scripts/track_recommend.py`；本系统只负责**配置、串联、推送、定时与留痕**。

## 一、数据流与模块对应

| 环节 | 实现 | 产物 |
|---|---|---|
| 行情获取与清洗 | Tushare Pro（`daily`/`daily_basic`/`limit_list_d`/`ths_member`），`datahub` 缓存与冻结 | `data/backtest/cache/marketx_*.pkl`、`data/member_snapshots/` |
| 题材与因子计算 | 涨停梯队、新闻题材、量价指标（量比、20 日均额、距 MA20、ATR、换手率、流通盘） | `data/limit_up/`、`data/news/` |
| 策略选股 | 低吸硬门槛 → 每题材 1 只 → Ridge 预测 T+3 相对上证超额 → 每日第 1 名 | `reports/theme_pick_<date>.json` |
| 风险控制 | 主板/非 ST/上市满 60 日/未涨停；震荡市不推荐；风险预算闸门；**不设保护止损**（12ATR 灾难止损）；失败回退 c_all3 | `action.gate`、`orders.skip_reason` |
| 历史回测 | `short_horizon.simulate` 真实撮合（整手、最低佣金、税费、滑点、1% ADV 容量）；复权标签 + purge | `artifacts/excess_model_*.json` |
| 股票池生成与记录 | 订单行、台账、逐日结算 | `data/live/pick_ledger.jsonl`、`settlement.jsonl` |
| 结果推送 | `quant/notify.py`：file/console/企业微信/Server酱/SMTP | `reports/push/daily_<date>.md`、`.json` |
| 追踪表刷新 | 推送成功后**立即**执行 `scripts/feishu_track_sheet.py --update`（失败只告警） | 飞书表格（`config/feishu_sheet.json`）+ 本地 XLSX |
| 并发保护 | 单实例锁 `artifacts/.quant_run.lock`（TTL 30 分钟）：已有实例在跑时直接跳过 | — |
| 定时与留痕 | `scripts/quant_system.py` + WorkBuddy 自动化 / Windows 计划任务 | `logs/quant_system.jsonl` |

## 二、快速开始（三条命令）

```bash
cd E:/quant-dragon

# 1) 自检：Python、依赖、策略一致性、推送渠道、最近产物、Tushare 连接
E:/anaconda3/python.exe scripts/quant_system.py doctor

# 2) 完整每日流程：主流程 → 生成推荐 → 推送 → 写入 logs/quant_system.jsonl
E:/anaconda3/python.exe scripts/quant_system.py run --date 20261106

# 3) 只看本次推送内容（复用产物，不重跑主流程）
E:/anaconda3/python.exe scripts/quant_system.py push --date 20261106
```

`--date` 可省略，默认当天；非交易日由引擎回退到最近已完成交易日。
其他子命令：`config`（配置对照）、`backtest`（干净口径滚动样本外）、`schedule`（定时方式）。

## 三、配置

### 1. 运营配置 `config/quant_system.toml`

| 段 | 作用 |
|---|---|
| `[system]` | 系统名、时区、数据 Python 路径（必须用 Anaconda） |
| `[universe]` | 股票范围声明：主板、非 ST、上市满 60 日、当日未涨停、题材池规模 |
| `[strategy]` | 选股规则与调仓周期：排序键、每日只数、持有天数、震荡过滤、止损、进出场 |
| `[schedule]` | 盘前主任务时间、补跑守护时间、是否仅交易日 |
| `[notify]` | 接收渠道列表、输出目录、是否精简、字数上限、0 推荐与失败是否也推送 |
| `[notify.wecom]` / `[notify.serverchan]` / `[notify.smtp]` | 各外部渠道参数 |

### 2. 策略参数单一源

`[strategy]` 段会与 `config/strategy.py` 逐项对照（`doctor` / `config` 可查看）。
**若不一致，系统会报 DIFF，且不会用 toml 静默覆盖生产策略**。要改策略，请改 `config/strategy.py`
并同步 toml，避免出现"配置文件写一套、实际跑另一套"。

### 3. 调仓周期

当前口径为**每日选股、T+1 开盘买入、持有 3 个交易日后开盘退出**，即
`entry = "next_open"`、`exit = "t_plus_3_open"`、`hold_days = 3`。
这是经过真实费用验证的口径：持有 1~2 日扣费后为负，固定止盈不优于到期退出。

## 四、推送渠道配置

默认 `channels = ["file", "console"]`：本地文件 + 控制台，**开箱即可用，不依赖任何外部账号**。

### 企业微信群机器人

1. 在企业微信群中添加「群机器人」，复制 webhook。
2. 填入 `config/quant_system.toml`：
   ```toml
   [notify]
   channels = ["file", "wecom"]
   [notify.wecom]
   webhook = "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=你的key"
   ```
3. 执行 `push --date 20261106` 验证；返回的 `daily_<date>.json` 会记录 `sent/failed/skipped_not_configured`。

### Server 酱

```toml
[notify]
channels = ["file", "serverchan"]
[notify.serverchan]
sendkey = "你的 SendKey"
```

### 邮件 SMTP

```toml
[notify]
channels = ["file", "smtp"]
[notify.smtp]
host = "smtp.qq.com"
port = 465
ssl = true
username = "你的邮箱"
password = "SMTP 授权码（不是登录密码）"
from = "你的邮箱"
to = ["接收邮箱"]
```

**安全**：webhook、SendKey、授权码属于敏感信息。`config/quant_system.toml` 若已填写真实密钥，
不要提交到公开仓库；可先 `git update-index --skip-worktree config/quant_system.toml` 或改用本地副本
`--config path/to/local.toml`。

**未配置的外部渠道会被跳过并明确标注**，系统不会把「没发出去」写成「已发送」。

## 五、每个交易日自动运行

### 方式 A：WorkBuddy 自动化（推荐，已在用）

已注册 3 个任务（2026-11-07 重建，旧任务已删除）：

| 时间 | 任务 ID | 内容 |
|---|---|---|
| **09:00 每工作日** | DSH `schedule-43727de6` | `quant_system.py run`：选股 → 推送 → 留痕（数据全齐后执行） |
| **09:20 每工作日** | DSH `schedule-e43c1ffc` | 补跑守护：产物/推送缺失才补跑一次 |
| 18:30 每工作日 | `9ee626c0` | `track_recommend.py`：建仓 + 结算 + 战绩 |

非交易日由引擎按交易日历自动回退；如需收盘后复盘推送，可再加 16:40 的 `push` 任务。
三个任务只绑定 `tushare` 连接器，避免启动时加载无关连接器。

### 方式 B：Windows 任务计划程序

执行 `E:/anaconda3/python.exe scripts/quant_system.py schedule` 会打印完整 `schtasks` 命令。
注意：`schtasks` 只按星期几触发，不识别法定节假日；严格按交易日历请用方式 A。

## 六、产物与日志

| 文件 | 内容 |
|---|---|
| `reports/push/daily_<date>.md` | 当日推送全文（推荐、依据、指标、风险提示） |
| `reports/push/daily_<date>.json` | 每个渠道的发送状态、是否截断、模型元信息 |
| `logs/quant_system.jsonl` | 每次 run/push/backtest 的时间、日期、推荐数、退出码、耗时、推送状态 |
| `artifacts/quant_system_run_<date>.log` | 主流程完整日志（含各子步骤） |
| `reports/theme_pick_<date>.json` | 选股产物（题材、候选、订单、闸门原因） |
| `reports/pick-latest.html` | 可视化推荐报告 |

**0 只推荐也会推送「今日不买」**；主流程失败时会推送运行告警（可在 `[notify]` 关闭）。
这两点是为了避免"系统没跑"和"今天没机会"在接收端看起来一样。

## 七、回测与研究

```bash
# 干净口径：复权标签 + 三折 walk-forward + purge 3 日 + 真实撮合
E:/anaconda3/python.exe scripts/quant_system.py backtest

# 只看 2025-07 之后样本（更快）
E:/anaconda3/python.exe scripts/quant_system.py backtest --quick
```

研究扩展（不进生产推送）：
- `research/institutional/institutional_model.py`：全市场 PIT 基线（上市/退市/历史 ST/行业/多源特征；
  2026-11-08 由 `scripts/` 迁入，旧路径已不存在）。
- `scripts/pit_members.py`、`scripts/pit_theme_tags.py`：可回补的历史成分与题材标签。

## 八、故障排查

| 现象 | 处理 |
|---|---|
| `doctor` 报策略 DIFF | 改 `config/strategy.py` 或 toml，使两者一致；不要只靠 toml 改策略 |
| 主流程退出码非 0 | 看 `artifacts/quant_system_run_<date>.log`，常见为 Tushare 限流/额度、网络、冻结拒绝 |
| 推荐为 0 | 先看 `orders.skip_reason`：题材退潮、风险预算不满足、震荡市均会导致 0，这是正常风控输出 |
| 外部渠道 failed | 看 `reports/push/daily_<date>.json` 的 detail；本地文件仍会保留完整内容 |
| 产物被冻结拒绝 | 跨日重跑默认拒绝改写历史产物；确需重算请按提示显式 `--force-refreeze`，并注意旧报告可能已被照做 |

## 九、合规与风险

本系统输出仅为量化研究参考，不构成投资建议、不承诺收益、不预测具体股价点位。
历史回测含成分快照前视、样本外区间有限、特征覆盖不完整等限制；实盘还受滑点、流动性、
涨跌停与交易规则影响。请结合自身风险承受能力独立决策。

**风险提示：以上内容仅供研究参考，不构成投资建议。市场有风险，投资需谨慎。**
