# 离线复算与读表

[结论](README.md) · [交易规则](METHOD.md) · [证据与限制](EVIDENCE.md) · [项目验证范围](../../docs/A21337_VALIDATION.md)

## 复算

在 Windows 项目根目录 `E:/quant-dragon` 运行。前两个命令分别在全新的临时研究目录复算全部 80 张主表和 27 张专项表。第三个命令核对清单、文档、年度单元格、185195 配平、换号和嘉澳环保漏单后的成交。通过时逐表比对解压内容，原文件不改。复算需要保留本地原始数据以及本轮引用的历史研究包。无需运行线上任务、网络拉取或飞书操作。

```powershell
& 'E:/anaconda3/python.exe' -B -m research.d2w_v4_20261220
& 'E:/anaconda3/python.exe' -B -m research.d2w_v4_20261220 --benchmark
& 'E:/anaconda3/python.exe' -B -m research.d2w_v4_20261220 --check-report
```

主研究 496,460 行，专项 27,306 行。行数包括重复情景、年度、起点及多个重叠方案，不能视为独立样本量。默认不落地大网格。若自行留存新版本，可加 `--export 新子目录名`，只能在当前研究目录下新建、不能覆盖。不得把研究表或临时目录放进线上依赖。临时研究进程退出后释放文件映射。

入口 [__main__.py](__main__.py) 调用前序样本核对和离线暂存。依赖本机的 [行情和候选](../regime_v4_20261219/)、[限价交易机](../auction_v4_20261219/)、[逐笔与截断核验](../board_v4_20261220/)、[五指标及上次结果](../ladder_v4_20261220/)。行情来自历史本地缓存。复算先核对原候选，逐日重建市场统计，校验原件摘要。源数据缺失、输入更改或核验未通过时需要先查原因，不用旧报告回填。

## 表格位置

[主清单](results/manifest.json)和[专项清单](benchmark_results/manifest.json)记录每张 CSV 的 SHA-256、行数和位置。`place` 为点时直接在同目录打开，其余见[主明细包](results/detail.zip)和[专项明细包](benchmark_results/detail.zip)。所有 CSV 使用带 BOM 的 UTF-8。主要数值以小数表示，如 0.0705 表示 7.05%。价格和穿透深度以分计，代码保留市场后缀。读取 `mode` 列时使用 `df["mode"]`，避免和 pandas 方法重名。

| 目的 | 表与关键字段 |
|---|---|
| 重置起点与滚动 | annual 的 origin 为独立起点，year=0 为账户全段，gain 是当年或全段收益，cumulative 是从该起点到当前年末的累计收益，dd 为对应区间最大收盘回撤。periods 的 stop 不含当天，0 表示用到数据末日。carry 为 2020 年起原账户进入注册制后的区间。walk_ledger 记录新政策与原仓沿用政策 |
| 指标与预算 | signals 对应当日市场状态。orders 为所有有原始首名的计划参数，尚未判断是否持仓，不能充当实际下单流水。trades 为真实模拟回放的逐笔成交，leg=0 为领涨，1 为突破，stock 是复权个股回报，account 是该笔对账户的收益率，reserved 是预算比例，used 为实际投入占比 |
| 网格和编号 | selection、stress_selection 记录每个阶段的选择。`id = 报价及卖点序号 × 290 + 振幅及仓位序号`，从 0 起，按 [designs.py](designs.py) 的顺序编解码。reach 是单起点达标数，joint 是三个起点交集，frontier 是回撤约束下的最优值。同一批参数做多次估价不重复计为新策略 |
| 振幅与风险 | exposure 的 avg_paid 和 mean 均为按成交笔计算的投入均值，vol 为年化波动，cap 为预留达到 62.5% 的次数。shuffle 的 cap 统计额外减仓前达到 1.25 倍的次数。equal 为按成交投入或波动配平，daily_equal 为含空仓日的日均市值比例配平 |
| 成交压力 | stress 为不同估价、延卖及交易限制。tickets 的 slot=0 为买，2 为卖，extra 为严格穿价深度，bars 为穿价分钟线数量，负数表示缺证。depth 为单一约束下完整重放，conditional 为同一对策略共同短暂穿价日期的枚举，outages 为共同故障日历，walk_depth 为年切换及固定方案的二次核验 |
| 收益依赖 | head 以 leader 指定哪套策略的前几笔，tag 为受测方案。fixed 固定余下收益，orders 整天漏买，companies 禁买相关股票。once、shared_once、double、shared_pairs、cluster_pairs 记录按日或组合的影响。终值相对差统一为各自期末净值之比减 1 |
| 过拟合 | blocks 按季度的对数增量，envelope 为符号编号的全网格最大值，multitest 为单点和筛选后尾部比例。intervals 固定月度路径重抽，rolling 按月重启账户，roll_pairs 的 full_only=True 排除起止残月。不同证据视角不应合并为独立概率 |
| 线上对照 | 专项 shortlist 的 passes 是 3 个起点 × 5 个情景达标次数。comparison 的 paths 以日净值取小数 10 位后统计不同路径数。filters 按编号留足 487 组明细，nearest 是选中点及 16 个一步邻居，center 标记 185195 |

## 三个直接查数示例

```python
from pathlib import Path
from zipfile import ZipFile
import pandas as pd

root = Path("research/d2w_v4_20261220/results")
annual = pd.read_csv(root / "annual.csv")
print(annual.query("origin == 20230410 and mode == 'matched' and year == 0")[["tag", "w", "n", "win", "gain", "dd"]])
print(pd.read_csv(root / "trades.csv").query("tag == 'W' and start == 20230410 and buy == 20260512"))
with ZipFile(root / "detail.zip") as z:
    with z.open("shared_once.csv") as stream:
        print(pd.read_csv(stream).query("start == 20230410 and tag == 'Best' and base == 'W' and side == 0"))
```

## 实现校验

原网格 [sweep.py](sweep.py) 复用同一报价下的未调预算路径，按每笔实际持仓日重算 290 个预算。对照[独立账户机](accounts.py)、[完整时间检验](causal.py)、[压力逐次成交](execution.py)和[分钟压力批量实现](defensive.py)。分钟第五低价与第五高价等同于至少 5 根有效分钟线发生严格穿价的边界。开盘已严格穿价的跳过此附加压力，缺少分钟的另作保守情景。按交易日只加入最早的一次拒绝并重算。局部提速仅改变同一股票分钟数据的分组，原读取与快速读取的 3,012 行边界表及 1,432 行补充核验表一致。

[成交压力专项](benchmark.py)独立计算 487 组条件的 15 个情景。季度的全网格校正以同一原主网格为全集。对 185195，可用专项年度表期末净值除以 v4 期末净值得到对数差，在主明细 envelope 表逐行计算 `max_raw − v4` 并比较。单点比较要用该候选逐日净值按季度计增量后，按 mask 的每一位同时换号。
