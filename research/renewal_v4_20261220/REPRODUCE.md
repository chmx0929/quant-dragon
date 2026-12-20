# 离线复算与文件索引

[结论](README.md) · [年度](ANNUAL.md) · [买卖](RULES.md) · [续持和分配](DEPENDENCE.md) · [成交压力](RISK.md) · [可靠性](VALIDATION.md) · [历史资料边界](../../docs/A21337_VALIDATION.md)

本目录属于研究。原始估价、严格估价和全部模拟都不进入线上。仅使用项目既有数据及离线验证包，不执行收盘计划、晨核、发布、替换凭据或联网拉取。

## 如何核对

在项目根目录用 PowerShell 执行。第一条只读本轮结果，核对清单、逐表校验值、年度与逐笔恒等式、案例和各报告。第二条从历史验证包、冻结候选面板和历史行情重建指定阶段，不覆盖已有证据。第三条执行全部 41 个阶段，耗时最长。重建过程使用临时目录和独立的 Numba 缓存，结束即清理。必须开启 Python 断言。

```powershell
$p = 'E:/anaconda3/python.exe'
& $p -B -X utf8 -m research.renewal_v4_20261220 --check-report
& $p -B -X utf8 -m research.renewal_v4_20261220 --phase performance execution confirm --threads 12
& $p -B -X utf8 -m research.renewal_v4_20261220 --threads 12
```

本机为 Python 3.13.9、NumPy 2.3.5、Pandas 2.3.3、Numba 0.62.1、SciPy 1.16.3。保持这些版本有助于复现随机数、浮点及 CSV 精度。默认使用当前目录已有的先前阶段表再作交叉对照。选取阶段时直接使用 [phases.py](phases.py) 的名称。首轮试算四批另存 trial 前缀，只验原摘要与表内容，不用它们作为正式选择输入。命令行重建只按现有清单逐表比较。首次封存的导出选项拒绝所有已存在的阶段。

[每一阶段](results/)都有 manifest.json，列出表的行数、SHA-256 和存放位置，大表在同目录 detail.zip。哈希针对解包后的原始 CSV，换行统一为 LF。复算不会替换文件。示例按成交和持仓日查询，可替换为任意已存的阶段与表名。

```powershell
& $p -B -X utf8 -c "from research.renewal_v4_20261220.storage import get; x=get('confirm','states'); print(x[(x.tag=='GH45') & (x.symbol=='002739.SZ')])"
```

## 表与字段

| 文件 | 用途 |
|---|---|
| [全部年度](complete_annual.csv) | 严格、原估价和首根穿价分钟变体按独立起点分窗，年度为全段或日历年。收益和回撤采用小数 |
| [按同股同日合并的成交](trades.csv) | 两个严格窗口分别开账，列出股收益、买款、对数贡献、买卖证据和延迟。同一交易可在两窗各出现一次 |
| [逐单复核](orders.csv) | 报价和日高低为分，竞价价为元。估算价零表示当日未成交。窗口 strict 为注册制后，recent 为直接竞价资料期。账户侧从 0 开始，0 是单仓或快侧，1 是慢侧。买单份额 −1，卖单 0 或 1。未拆分的快侧也可以在份额 1 |
| [续持事件](renewals.csv) | 只改变指定信号当笔，重走全部现金，比较续持和不续的差。对数增量不等于单日涨跌幅 |
| [压力结果](pressure.csv) | 首日为 20230410 或 20250116。情景标记与 [pressure.py](pressure.py) 相同，期末持仓按收盘盯市 |
| [校验清单](checksums.json) | 研究源码、说明、导出表和逐阶段表索引的摘要。用于发现工作树内容改变 |

- [输入与选择](inputs.py)保留研究计划摘要。上游采用旧版只读重建器和冻结的两门候选历史。[原型复核](reference.py)先对齐六个对照，用旧引擎只关闭换股，再与新引擎核对。上游截断见 [upstream.py](upstream.py)。
- [策略编码](rules.py)规定每侧 29 项和调拨 7 项。[当日决策](decisions.py)计算强度与续持，[账户](account.py)结算，[独立核算](oracle.py)另算现金和订单，[审计表](ledger.py)连接账户与原始记录。旧对照使用 [上一轮引擎](../rotation_v4_20261220/engine.py)。
- performance 为初始代表与对照，confirm 为 GH40 和 GH45。nav 按日净值，deals 合并交易，orders 含未成交，states 为收盘判断，marks 为当日持有价值与现金流，triggers 为首次卖因，plans 含未发买单的原因，risk 含同波动和滚动留现。execution 和 confirm 的 evidence 给出逐单穿价证明。
- 追加表 supplement 保留原始行号 R30894 与 R30898，对应 GH40 和 GH45。根据[分支映射](pair.py)逐信号还原。第一轮为 [catalog](results/catalog/) 原始标签。KK4 为双 K 四日，J 为慢侧分批，T_mean、T_raw、T_pressure 是按历史顺序重新选参的三个原方案。
- [初始筛选](screen.py)只保存分块摘要、参数序列摘要和各类极值位置。大网格完整回算时按相同顺序重新生成候选及复核摘要，避免存储每一批的全量日历矩阵。单独保留了 [39,375 个追加位置](results/secondary/detail.zip)。
- 证据层检查包括逐日截断、独立现金账核对、日内时间顺序、临时参数覆写前的持仓不变、共同故障、估价与价量核验。参数集按后见结果设计的部分不因这些检查变成盲测。
