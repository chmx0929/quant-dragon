# H01 尾盘回马枪纸面扫描 SOP

> [策略研究 / 尾盘回马枪](../research/huimaqiang/README.md)已停止选参。保留纸面记录和原有外部接口。命令中的 `live` 表示实时扫描，不向券商下单。

版本 `H01-HUIMAQIANG-v1`，更新于 2026-12-12。独立记录纸面信号，不管理真实持仓，不自动下单。当前扣费组合回测为亏损，详见 [H01 研究记录](STRATEGY_HUIMAQIANG_V1.md)。

## 工作日 14:46 启动

时间按上海时区解释。`config/v7.py::SCHEDULE` 仅列出预期调度，平台是否启用需查实际配置。`--mode live` 是在线纸面扫描，也是省略模式时的默认行为。以下命令会查询交易日历，有候选时获取腾讯行情并保存本地报告。

```powershell
E:/anaconda3/python.exe scripts/huimaqiang_scan.py --mode live
```

1. 独立读取交易日历。非交易日跳过。对照最近十个交易日核查原始日线 `marketx_live_raw.pkl`、涨停池 `limit_list.pkl`，并要求证券主表 `v7_security_master.pkl` 至少覆盖上一交易日。
2. 取过去第 2 到第 5 个交易日的合格首板。没有候选时可提前结束。候选非空则等待至 14:50:05，取腾讯报价，运行窗口需覆盖等待时间。
3. 仅接受当天 14:50 这一分钟的个股时间戳。逐股检查名字、价格、最低价、成交额与参考昨收。任何候选缺报价或时间不符，整池不出信号并报告错误。
4. 按 [信号规则](STRATEGY_HUIMAQIANG_V1.md) 判断，涨停不追。每条通过记录含信号参考价、按参考价估算的止盈止损和对应时间，均未确认成交。

## 结果判读

默认产物为 `reports/hmq_live_YYYYMMDD.json`。重复运行若仅产生跳过或故障且已有当天正式快照，另存 `reports/hmq_skipped_YYYYMMDD.json`。

| 退出码 | 含义 | 处理 |
|---:|---|---|
| 0 | 正常扫描或合法跳过 | 先读 `skipped`，再区分无候选、无信号和已触发 |
| 1 | 日历、行情或快照窗口故障 | 查看 `note` 及 `missing`，不可按无信号处理 |
| 8 | 日线、涨停池或证券主表过期 | 补齐数据，窗口外只能历史回放 |

- `candidate_pool` 表示候选数量。`precheck_summary` 分列昨日未破位、昨日破位和信息不足的数量。昨日破位和上市天数仅作标记。
- `signals` 表示快照通过，按板块涨停家数由多到少、换手率接近 10%、代码升序排列。`rejected` 记录失败原因。扫描器没有账户状态，纸面账户另行核对单仓、同一首板不重复成交、卖出日不重入。
- 核对成交和出场时，沿用研究记录中的下一分钟价格、T+1、止盈止损和到期顺延，记录真实时间、未成交及滑点差异。

## 离线核对

```powershell
E:/anaconda3/python.exe scripts/feishu_hmq_sync.py --dry-run --file reports/hmq_live_20261211.json
E:/anaconda3/python.exe scripts/huimaqiang_scan.py --mode replay --date 20261211 --out artifacts/hmq_replay_day.json
```

- 第一条要求该日期的 `live` 报告已经存在，示例日期可替换。省略 `--file` 时默认读当天的 `live` 文件。`--dry-run` 仅本地预览。去掉该选项将重写飞书「回马枪信号」表头并追加记录，重复调用可能重复写入。显式传入历史 `live` 文件同样可以触发写入。
- 第二条写入本地回放文件，不能作为飞书脚本输入。`replay` 与 `live` 只产出信号，组合模拟另见[单仓回测](../research/huimaqiang/huimaqiang_portfolio.py)。扫描器不调用飞书同步、运行日志或通知脚本。
