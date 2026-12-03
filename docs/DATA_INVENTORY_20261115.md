# Tushare/本地数据盘点（2026-11-15）

## 可用的 Tushare 接口

在 20261113 实测返回非空：

- daily / daily_basic：全市场日线、换手、流通市值、PE/PB
- moneyflow：全市场资金流（小/中/大/特大单）
- stk_limit：精确涨跌停价
- suspend_d：停牌
- limit_list_d：涨停/跌停池
- top_list / top_inst：龙虎榜
- margin_detail：融资融券
- hk_hold：北向持股
- block_trade：大宗交易
- limit_cpt_list：涨停概念
- cyq_perf：筹码分布（成本分位）
- stk_factor：技术因子（MACD/KDJ/RSI 等）
- fina_indicator / income：财务指标/利润表
- dividend / repurchase / namechange：分红、回购、更名
- stock_basic：股票基础信息
- ths_index / ths_daily / ths_member：同花顺概念/行业/成分
- moneyflow_hsgt：沪深港通资金

## 样本日为空的接口

- express / forecast：对 000001.SZ 在 2025-2026 区间返回 0 行
- 可能是样本无事件，不一定是无权限

## 本地已有

- marketx EOD 2022-2026
- pit_stock_meta、ST、ths_full、news、pick、健康、台账
- 概念 708、指数 4、五方案、首板概率、regime

## 可探索的新假设

1. 首板事件：首板概率 → 次日开盘买入/持有 1 日
2. 资金流：大单净流入、5 日资金流
3. 筹码：cyq_perf 获利盘/成本集中度
4. 技术因子：stk_factor 的 MACD/KDJ/RSI
5. 融资/北向/龙虎榜/大宗
6. 题材轮动：ths_daily + ths_member

## 限制

- 历史多因子需要逐日拉取；token 速率有限
- 免费数据无逐笔/封单队列
- 财务/事件数据有披露滞后
- 不能用同段 OOS 反复选因子

## 产物

- scripts/research_data_inventory.py
- artifacts/data_inventory.json
