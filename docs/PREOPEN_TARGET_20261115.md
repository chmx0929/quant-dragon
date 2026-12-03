> ⚠ **本文为历史记录**：21:00 开盘前刷新调度已于 **2026-12-01 删除**。
> 现在数据刷新由 09:00 任务按需补齐（日线/ETF/概念/市值），
> `export_quantbox_preopen.py` 仍在仓库中，可手动运行。

# 量化看盘开盘前刷新与目标交易日（2026-11-15）

## 目标

每个交易日开盘前一晚 21:00，刷新量化看盘数据，确保：

- 数据日 = 最近已完成交易日
- 目标交易日 = 下一个交易日
- 五方案、首板概率、regime、组合、健康全部重新生成
- 快照归档，供盘后核验

## 调度

已创建每周 **周日~周四 21:00**（Asia/Shanghai）任务：

- 周日 21:00 → 数据周五、目标周一
- 周一 21:00 → 数据周一、目标周二
- 周二~周四同理
- 周五 21:00 不跑（下一交易日是周一，等周日）

脚本：scripts/export_quantbox_preopen.py

流程：

1. 判断 expected_market_date / expected_target
2. 跑 export_quantbox_all（rank/concepts/indices/schemes/regime/portfolio/health）
3. 跑 export_quantbox_first_limit
4. 再跑 health（把 first_limit 日期纳入）
5. 校验 market_date 与 target
6. 归档到 data/plugin/history/<数据日>/

如果当天 Tushare 日线未出，重试 3 次，每次间隔 5 分钟。

## 当前快照

- 数据日：20261113
- 目标交易日：20261116
- 首板概率：20261113 → 20261116
- 稳健低吸：regime 关闭，空仓

## 不能保证的事

用户要求“买入的股票 3 个交易日内一定高于买入价，排名越高涨幅越高”。

**这个无法用代码保证。**

- 任何策略都无法保证未来价格
- 3 日内高于买入价是事后结果，不是数据刷新能保证的
- 排名越高涨幅越高需要真实前向样本验证，不能写死

我们能做的是：

1. 保证数据和目标交易日正确；
2. 归档每晚推荐；
3. 盘后用 audit_quantbox_forward.py 统计：
   - 3 日内最高价是否高于目标日开盘价
   - 各排名档命中率
   - 排名与最高涨幅的单调性

这是测量，不是保证。

## 盘后核验

scripts/audit_quantbox_forward.py

- 读取 data/plugin/history/<数据日>/quantbox_schemes.json
- 取目标日开盘价
- 取目标日起 3 个交易日最高价
- 计算 hit / 平均最高涨幅 / Top1
- 输出 artifacts/quantbox_forward_audit.json

目标日未到时跳过。

## 产物

- scripts/export_quantbox_preopen.py
- scripts/audit_quantbox_forward.py
- data/plugin/history/
- data/plugin/quantbox_preopen.json
- artifacts/quantbox_forward_audit.json
