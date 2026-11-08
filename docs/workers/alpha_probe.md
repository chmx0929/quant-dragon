# Alpha 环节新数据探针报告（分析师预期 + 另类数据）

- 探测时间：2026-11-08
- 数据源：Tushare Pro，走项目既有 `datahub.rate_limit.get_pro()`（带限流 + 重试 + 3 分钟缓存）
- 探测窗口：2022-01-01 ~ 2026-11-08（区间内 A 股开市 **1172** 天）
- 原始明细：`artifacts/workers/alpha_probe.json`
- 账号：项目现有 token，实测未遇到积分不足；以下结论全部来自真实返回，未做任何覆盖数字的推测

---

## 1. 总览表

| 接口 | 可用 | 积分 | 关键字段 | 2022–2026 覆盖 | 每日/每次行数 | 结论定性 |
|---|---|---|---|---|---|---|
| `report_rc` 券商盈利预测 | ✅ | ~2000 | `report_date, quarter, eps, pe, roe, np, tp, rating, org_name, author_name` | 全区间：2022-01-04 ~ 2026-11-06 | 全市场按日 126~3157 行（34~269 只票/日）；单票 5 年 1654~4861 行 | **可直接做因子**（分析师预期核心） |
| `moneyflow_hsgt` 北向 | ✅ | 低 | `trade_date, north_money, hgt, sgt, south_money` | 1137 天，2022-01-04 ~ 2026-11-06（年度 236/233/233/237/198） | 1 行/日；单次查询硬上限 **300 行**，需按年/季度分段 | **半可用**：净买入口径 2024-08-19 断裂（617 天可用） |
| `index_global` 全球指数 | ✅ | ~2000 | `trade_date, close, pct_chg, open/high/low, vol` | SPX 1217 / IXIC 1217 / DJI 1218 / KS11 1184 / HSI 1190 / N225 1184 天 | 1 行/日/品种 | **只能做 regime 变量**（时区错位，非同日可得） |
| `fut_daily` 期货主连 | ✅ | 低 | `trade_date, close, settle, oi, oi_chg, vol, amount` | AU.SHF / SC.INE / CU.SHF / IF.CFX / I.DCE 各 1172 天，2022-01-04 ~ 2026-11-06 | 1 行/日/品种 | **可直接做因子**（无需拼接主力合约） |
| `forecast_vip` 业绩预告 | ✅ | VIP | `ann_date, end_date, type, p_change_min/max, net_profit_min/max, first_ann_date, change_reason` | 按 `period` 可查 2022Q1~2026Q1：663/1894/539/2901/373/218/261/188 行 | 单季度 188~2901 行 | **可直接做因子**（但必须按 period 拉） |
| `express_vip` 业绩快报 | ✅ | VIP | `ann_date, end_date, revenue, n_income, diluted_eps, diluted_roe, yoy_net_profit` | 按 `period` 可查 2022Q1~2026Q1：27/135/62/1405/26/10/16/19 行 | 单季度 10~1405 行 | **可直接做因子**（样本量小，偏辅助） |

补充试水（非必探，但顺手验证可用）：

| 接口 | 可用 | 说明 |
|---|---|---|
| `broker_recommend` 券商月度金股 | ✅ | 2022-11 / 2023-11 / 2024-11 / 2025-11 分别 222/194/474/369 行，覆盖 21~41 家券商、165~335 只票 → 现成的「一致预期强度」因子 |
| `stk_surv` 机构调研 | ✅ | 按 `trade_date` 可查，单日 125~400 行；**400 疑似单次上限**，需分段 |
| `hm_detail` 游资明细 | ✅ | 按 `trade_date`，2025-11-20 返回 216 行，含 `buy_amount/sell_amount/net_amount/hm_name` |
| `moneyflow_ind_dc` 东财行业资金流 | ✅ | 按 `trade_date`，2025-11-20 返回 981 行（行业级） |
| `stk_holdernumber` 股东户数 | ✅ | 单票 2022–2026 共 52 期（季度），可算户数环比降幅 |

---

## 2. 三个必须写进代码注释的坑

### 2.1 `report_rc` 的 `trade_date` 参数是无效的（静默忽略）

传 `trade_date=20221121` 返回的却是 `report_date ∈ [20261030, 20261107]` 的最新 5000 行——参数不报错、但完全不起过滤作用。**正确用法只有两种**：

```python
# A. 全市场某日新增预测
pro.report_rc(report_date="20261106")
# B. 单票时间序列
pro.report_rc(ts_code="000001.SZ", start_date="20220101", end_date="20261108")
```

另外 `ts_code + start_date/end_date` 在个别会话里会抛
`TypeError: '<=' not supported between instances of 'str' and 'float'`，
重试即可恢复（tushare 客户端内部日期比较问题），落库时要有重试。

### 2.2 `moneyflow_hsgt` 在 2024-08-19 换口径，不是缺数据

| 区间 | `north_money` 含义 | 绝对值均值 | 负值天数 |
|---|---|---|---|
| 2022-01-04 ~ 2024-08-16（617 天） | 北向**净买入**（万元） | 4,416 万 | 316 天（有正有负） |
| 2024-08-19 ~ 2026-11-06（520 天） | 北向**成交额**（万元）= `hgt + sgt` | 252,363 万 | **0 天** |

验证：断点后 `|hgt + sgt - north_money| < 1` 的比例 99.47%。
即 2024-08-19 起交易所停止披露每日净买入、只披露成交额。
**把整段当同一个因子用会得到「北向永远净流入」的假信号。**

### 2.3 `forecast_vip` / `express_vip` 的区间查询会静默截断

- `forecast_vip(start_date, end_date)` 只回 6500 行，且 `ann_date` 起点被推到 2025-07-15（`start_date` 被忽略），2022–2025H1 全部丢失。
- `express_vip(start_date, end_date)` 截断在 5000 行，实际只覆盖 2023-01-12 起，2022 年丢失。

**必须按 `period="YYYYMMDD"` 逐季拉取。** 逐季验证结果（行数）：
forecast 663 / 1894 / 539 / 2901 / 373 / 218 / 261 / 188；express 27 / 135 / 62 / 1405 / 26 / 10 / 16 / 19。

---

## 3. 逐接口可用性细化

### 3.1 `report_rc` —— 最值得接入的第一名

- 字段 21 个：`ts_code, name, report_date, report_title, report_type, classify, org_name, author_name, quarter, op_rt, op_pr, tp, np, eps, pe, rd, roe, ev_ebitda, rating, max_price, min_price`
- 单票样例（000001.SZ，2026-11-05，国泰海通）：`quarter=2026Q4, eps=2.11, pe=5.52, roe=8.78`；同一份研报同时给出 2027Q4 的预测，说明 `quarter` 是未来报告期，**可以直接构造成「FY1/FY2 一致预期」**。
- 单票时间序列密度：000001.SZ 192 个公告日 / 1654 行；300750.SZ 501 日 / 2973 行；600519.SH 548 日 / 4861 行 → 日均 3~9 份研报，做「近 30/90 日预测修正」绰绰有余。
- 全市场每日覆盖（抽样 5 天/年，非全量遍历）：2022 155~752 行 / 34~180 只、2023 147~1072 行 / 49~269 只、2024 126~598 行 / 41~167 只、2025 165~615 行 / 54~171 只、2026 238~901 行 / 76~203 只。**覆盖率有明显季节性**：4 月/8 月/10 月季报窗口高，年末最低（2022-12-30 仅 155 行、34 只票）。
- 缺失情况：`tp`（目标价）、`rating`（评级）、`np`（净利润）大面积 `nan`；`eps / pe / roe` 相对完整。→ 用 `eps` 做核心，`tp/rating` 做辅助并降权。

### 3.2 `moneyflow_hsgt` —— 分段可用

- 7 字段：`trade_date, ggt_ss, ggt_sz, hgt, sgt, north_money, south_money`
- 覆盖 1137 天而非 1172 天：只在沪深港通**共同开市日**有数据，属正常，不是断档（2026 年 198 天 = 年内至今）。
- 只有 5 天 `north_money` 为空。
- 单次返回上限 **300 行**（直接查 2022-2026 只回 2025-07-30 起的 300 行），必须按年或季度切块。

### 3.3 `index_global` —— regime 变量

- 11 字段：`ts_code, trade_date, open, close, high, low, pre_close, change, pct_chg, swing, vol`
- 覆盖：SPX 1217（2022-01-03 ~ 2026-11-06）、IXIC 1217、DJI 1218、KS11 1184、HSI 1190、N225 1184。KS11/N225/HSI 少 30 天左右，是各地假期差异，正常。
- **不能直接当 T 日因子**：美股/韩股 T 日收盘晚于 A 股 T 日收盘，必须 `shift(1)` 才无未来函数；HSI 与 A 股同日但收盘 16:00 也晚于 A 股 15:00。→ 定位为隔夜情绪 regime 变量。

### 3.4 `fut_daily` —— 可以直接做因子

- 15 字段：`ts_code, trade_date, pre_close, pre_settle, open, high, low, close, settle, change1, change2, vol, amount, oi, oi_chg`
- **主连代码可直接用**，不需要 `fut_mapping` 拼接：AU.SHF / SC.INE / CU.SHF / IF.CFX / I.DCE 各 1172 天，2022-01-04 ~ 2026-11-06 全覆盖（2025 年 243 天，比 A 股交易日多 1 天，夜盘/调休导致，属正常）。
- 注意交易所后缀：原油是 **SC.INE**，不是 IFE（初探用 `SC.IFE` 返回 0 行）。
- `oi / oi_chg` 是关键——持仓变化比价格更能刻画资金博弈。

### 3.5 `forecast_vip` / `express_vip` —— 可用但样本稀疏

- forecast 13 字段含 `type`（预增/预减/扭亏/首亏/略增/略减/续盈/续亏 + `p_change_min/max` + `net_profit_min/max` + `first_ann_date` + `change_reason`），是最好的「业绩超预期」原始材料。
- express 17 字段含已实现的 `revenue / n_income / diluted_eps / diluted_roe / yoy_net_profit`，是「预告 → 快报 → 正式财报」链条的中间真值，可用于验证预告可信度。
- 季度样本量偏低（express 2024Q1 仅 10 行），单独做横截面因子会稀疏，建议做**事件型**信号（公告后 N 日超额）而不是全市场打分。

---

## 4. 建议：先接哪两个

### 第一优先：`report_rc`（分析师预期，唯一真正的「新信息维度」）

理由：
1. 2022-01 ~ 2026-11 完整覆盖，全市场每日 100~3000 行，单票 5 年 1600~4900 行，密度足够做时序修正因子。
2. 现成 6 个可直接算的因子，且与项目现有价量/基本面因子相关性天然低：
   - **预期修正动量** `FY1_EPS` 的 30/90 日变化率（`eps` 按 `report_date` 对齐）
   - **覆盖广度** 近 30/90 日研报数、参与机构数（`org_name.nunique`）
   - **分歧度** 同 `quarter` 下 `eps` 的截面标准差 / 均值（离散度越高越不确定）
   - **目标价空间** `tp / close - 1`（注意 `tp` 缺失率约 60%~80%，需按缺失降权或只做有值子集）
   - **评级迁移** `rating` 变动（同样缺失严重，先统计缺失率再决定）
   - **首次覆盖事件** 该票 250 日内首次出现研报（`org_name` 首次）
3. 落库成本可控：按 `report_date` 逐日拉 1172 天即可，单日一次调用，全量约 40 万行级别；按 `ts_code` 拉则需按票循环，适合增量。
4. **必须做的时点处理**：用 `report_date`（研报发布日），不是 `quarter`（预测期）；回测信号在 `report_date` 收盘后才可用，T+1 开盘建仓。

风险：`np/tp/rating` 缺失严重，先只上 `eps / pe / roe`。

### 第二优先：`fut_daily`（商品/股指主连，跨资产 regime 与周期股传导）

理由：
1. 1172 天**零缺口**，主连代码直接可用，接入成本最低（一次 `ts_code` 查询覆盖全区间）。
2. 与 A 股行业轮动的传导链清晰：AU.SHF → 贵金属/黄金股，CU.SHF → 有色，SC.INE → 石化/油服，I.DCE → 钢铁/煤炭，IF.CFX → 大盘 beta / 基差情绪。
3. 可算因子：品种 20 日动量、`oi_chg` 持仓变化、`settle-pre_close` 基差、以及「商品动量 × 对应行业」的条件收益。
4. 相比 `index_global`，`fut_daily` 与 A 股**同一个交易时段**，无时区错位，可以直接做 T 日因子。

### 不推荐优先接

- `moneyflow_hsgt`：净买入口径只有 617 天（2022-01 ~ 2024-08），2024-08-19 后变成交额，跨断点不可用。除非只做 2022–2024 的子样本研究，或明确只用「北向成交额占比」做活跃度 regime，否则性价比最低。
- `index_global`：只能 shift 后做隔夜情绪 regime，信息量被 A 股自身开盘价吃掉了大半。
- `express_vip`：季度样本 10~1405 行，只适合做事件研究，不适合全市场横截面打分。

---

## 5. 复现方式

探针脚本未写入仓库（按约束只产出两个文件）。关键调用：

```python
import sys; sys.path.insert(0, "e:/quant-dragon")
from datahub.rate_limit import get_pro
pro = get_pro()

pro.report_rc(report_date="20261106")                      # 全市场当日
pro.report_rc(ts_code="000001.SZ", start_date="20220101", end_date="20261108")
pro.moneyflow_hsgt(start_date="20240101", end_date="20241231")   # 单次 ≤300 行
pro.index_global(ts_code="SPX", start_date="20220101", end_date="20261108")
pro.fut_daily(ts_code="AU.SHF", start_date="20220101", end_date="20261108")
pro.forecast_vip(period="20221231")                        # 必须按季
pro.express_vip(period="20221231")                         # 必须按季
pro.broker_recommend(month="202511")                       # 月度金股
```
