# 从固定输入复算

[研究结论](README.md) · [比较表](COMPARE.md) · [搜索边界](SEARCH.md) · [验证限制](../../docs/A21337_VALIDATION.md)

仓库根目录 `E:/quant-dragon`。使用 Windows PowerShell 和本机 Anaconda 的 Python 3.13.9、NumPy 2.3.5、pandas 2.3.3、Numba 0.62.1。计算使用断言，不能加 `-O`。无远端补表、正式任务或消息写入。准备输入沿用[历史输入提取](../auction_v4_20261219/reproduce.py)及[上一轮固定账户](../duo_v4_20261220/REPRODUCE.md)。跨研究引用仅用于复核，不作为线上数据源。

## 归档和报告

```powershell
$p = 'E:/anaconda3/python.exe'
& $p -B -X utf8 -m research.exit_v4_20261220 --check-report
```

[review.py](review.py)校验 23 份已标记摘要的约定、38 个阶段的 434 个表及 4,043,162 行、图表依据与报告。先检查每个阶段的 manifest，再按表取出未压缩字节，统一 LF，核对 SHA-256 及行数。存在压缩明细时也检查 ZIP 内的文件名列表。根目录代码、说明、CSV、本机派生证据和所有阶段清单另由 [REVIEW.json](REVIEW.json) 记录。摘要校验用于发现修改，不是第三方审计。

主段对 940 个标签各 887 个交易日独立重建上一日现金、当日持仓、买卖金额、跨年峰值、胜率、波动与夏普，共 4,700 个全段或单年结果。逐笔校验 59,483 笔合并交易、245,588 条委托和 510,799 条逐侧日记录。主目录只展开 137 个重点标签的交易和委托，完整表保留在分阶段归档。重复策略在不同实验中可以重名入围，各标签保留原来源。

## 重新运行

```powershell
& $p -B -u -X utf8 -m research.exit_v4_20261220 --phase joint
& $p -B -u -X utf8 -m research.exit_v4_20261220 --phase roll
& $p -B -u -X utf8 -m research.exit_v4_20261220
```

前三行分别复算慢侧分批、顺序重选和全部阶段。九百余个账户标签只包含有逐日明细者，完整网格按块统计。全跑会触发多次 Numba 编译，时间明显长于 `--check-report`。入口 [__main__.py](__main__.py) 在仓库 tmp 下创建独立一次性目录，每个阶段启动新的 Python 进程、重新还原信号和历史资料，计算后逐表与旧归档比较并自动关闭临时目录。下游使用已校验的上游归档，整轮按以下顺序验证。单个阶段允许 `--export` 到本研究下尚不存在的子目录，仅供保存新实验，不能写回已有阶段。

| 顺序 | 阶段标识 | 作用 |
|---|---|---|
| 1–4 | grid、expand、clocks、accounts | 主网格、报价与状态扩展、旧账及逐笔复核 |
| 5–8 | simple、sprint、shortlist、bridge | 简化与快慢侧、入围、慢侧减仓 |
| 9–12 | stress、sequence、impact、diagnosis | 成交、截断、关键交易、分年龄与分支 |
| 13–16 | balance、spread、portfolios、pressure | 突破、三档分批、组合及反证 |
| 17–21 | family、inference、frontier、limits、partial | 共同换号、月份复抽、八组边界及部分成交 |
| 22–24 | route、triple、challenge | 原始报价与单项变更、任意漏三日、共同压力 |
| 25–30 | sleeves、funds、miss、adversary、weights、source | 单仓独立性、资金重选、错单、分解与本地缓存 |
| 31–33 | joint、jointcheck、multiplicity | 两份分别触发、压力、合并校正 |
| 34–36 | roll、rollcheck、universecheck | 截断训练与跨年承接、压力、所有证券日 |
| 37–38 | control、ties | 分解减仓、解释 34 个达标位置 |

## 查具体数据

```powershell
& $p -B -X utf8 -c "from research.exit_v4_20261220 import suite; print(suite.table('coverage','universecheck'))"
& $p -B -X utf8 -c "from research.exit_v4_20261220 import finalbook as f; print(f.gather('orders',['J_KK_part50']).query('signal==20240320').to_string(index=False))"
```

[suite.table](suite.py) 的第一个参数是表名，不带扩展名，第二个是阶段。可直接读普通 CSV 或 detail.zip 内的 CSV。原始字段 gain、win、dd、top3 为小数，日期为 YYYYMMDD，价格字段多为分。主目录中文 CSV 列名带 % 的已乘 100，不能再按小数百分比格式放大。对数贡献可大于某一日涨跌幅占比，不能当作单日收益。股票名称为历史归档简称序列。

## 可选本机二次核查

```powershell
& $p -B -X utf8 -m research.exit_v4_20261220.local
& $p -B -X utf8 -m research.exit_v4_20261220.local_extra
& $p -B -X utf8 -m research.exit_v4_20261220.local_universe
```

这三条额外读取当前机器上的公告、解禁、开盘、停牌、上下限、复权因子与日线，逐字节验证当时提取的窄表。若缓存后来更新，应查清来源差异。不要用新缓存自动覆盖旧证据。正常的复核使用已封存的[初始证据](local_evidence.json)、[七条新增](extra_evidence.json)和[其余证据](other_evidence.json)。所有风险标题只是保守反证，不构成解除风险的依据。
