# 离线复算与试验范围

[研究结论](README.md) · [逐年](ANNUAL.md) · [风险](RISK.md) · [规则](METHOD.md) · [反例](EVIDENCE.md) · [项目数据限制](../../docs/A21337_VALIDATION.md)

本目录为独立研究包。正式 v4 不读取这里的代码、结果和持仓。只在项目根目录 E:/quant-dragon 使用项目 Python，未启用优化选项。默认命令在新的 tmp 子目录重建数据和缓存，退出关闭临时目录。不运行正式任务，不读写远端表格，不得把研究成交导入生产。

## 执行

~~~powershell
$p = 'E:/anaconda3/python.exe'
& $p -B -X utf8 -m research.duo_v4_20261220 --check-report
& $p -B -X utf8 -m research.duo_v4_20261220 --phase challenge
& $p -B -X utf8 -m research.duo_v4_20261220
~~~

第一条核对归档和报告，不重跑大搜索。第二条只复算所列一组，依赖前组的已核对分表。最后一条按下表先后独立重建各组，并与原归档逐表比对。需要原始本地行情、分钟数据、案件与解禁、前序研究和发布包。使用 12 条 Numba 计算线程和单线程 BLAS。环境或输入不一致应先调查差异，不能用新结果覆盖旧证据。每阶段仅在创建独立新档时可选 --export 加本研究目录下未存在的目录名，日常复核不需要此参数。

| 阶段 | 实验与核验 | 归档 |
|---|---|---|
| search | 主网格、扩展报价、仓位、独立分支、资金配比 | [18 表](search/manifest.json) |
| accounts | 旧证据比较、年表、委托合并、两种实现、特征与交易日截断 | [21 表](accounts/manifest.json) |
| stress | 固定组合压力、同风险、漏单、相邻参数、启动日期 | [16 表](stress/manifest.json) |
| inference | 三种块长、对数贡献、多重选择、季度符号翻转 | [9 表](inference/manifest.json) |
| exits | 两侧领涨期限与动态退出，保留原突破时钟 | [11 表](exits/manifest.json) |
| defensive | K/W 叠加原 S 高板条件与成熟股版本对照 | [21 表](defensive/manifest.json) |
| rotation | 依当晚可知信息分配资金、四日信号频次与压力 | [21 表](rotation/manifest.json) |
| challenge | 冻结后同股限价、延卖、逐只拒买、调拨、相邻条件 | [15 表](challenge/manifest.json) |
| attribution | 逐个期限、整月拒买、两臂贡献、信号次序置换 | [7 表](attribution/manifest.json) |
| sequence | 单侧与共同中断、受影响交易和资金变动 | [4 表](sequence/manifest.json) |

总计 143 张表、563,126 行。15 份约定和归档清单在[只读核验](review.py)中另有摘要。各阶段 manifest.json 给出每张 CSV 的字节摘要、行数和位置。place 为点的直接读取，其余在本阶段 detail.zip。资金收益、回撤和胜率均为小数，股价字段 quote、px、bid、paid 用分。下例读取已打包的逐日资金和单侧故障后路径并验证来源。

~~~python
from research.duo_v4_20261220.suite import table

book = table("final_book", "challenge")
selected = book[(book.tag == "Four_H_Kpair") & (book["mode"] == "matched")]
print(selected.loc[selected.orders > 0, ["day", "target", "fresh", "reserved", "held"]])
path = table("seq_path", "sequence")
print(path[(path.kind == "case") & (path.tag == "Four_H_G50") &
           (path["first"] == 20260430) & (path.buy == 20260512)])
~~~

target 是信号日的理论左侧目标，fresh 是当晚实际用于定预算的左侧份额，reset 为上一晚决定在本日生效的调拨。left_fraction 是当日收盘份额。actual 为该份已计入全组合的累计损益，log 为合并批次对全段对数收益的贡献。arm 0 表示左侧，1 表示右侧。sequence 中 first_side、second_side 为 2 表示两边共同中断，−1 表示无该次事件。候选对照使用[逐笔](challenge/final_deals.csv)、[委托](challenge/final_orders.csv)和[分侧](challenge/final_parts.csv)。不得从研究表重建实际凭据。

## 搜索边界

- **主网格完整交叉**。W、K、G 三种市场和预算模板，领涨与突破额外折让各 0、10、20 bp，领涨期 5、6、7 天，突破期 3、4、5 天，突破跟踪关、2%、3%，到期提价关、25 或 40 bp。每侧 729 种，每组不同编号仅比较一次，保留同模板不同买卖点。合计 2,187 × 2,186 / 2 = 2,390,391 对。配比左侧 10% 至 90% 步长 10%，总计 21,513,519 个位置。不是同等数量的独立有效策略。
- **选择**。与 W 同窗同情景比较，按年化夏普、下行风险、扣掉最好两个正自然月后的收益、复合增长对回撤、胜率和回撤打分。各情景年化平仓至少八笔，按三情景最差 60% 和均值 40% 合并。再平均中心以及两边各六个买卖轴与配比的相邻一档。完整公式见[主网格约定](PLAN.md)及[实现](kernel.py)。主段共 1,052 个邻域评分高于 W，其中 W/K 430 个、K/K 622 个。主网格综合点为 K 模板的 60/40，前者沿用 K 买卖，后者领涨/突破总折让 60/10 bp、6/4 日、跟踪 3%、提价 25 bp。[分组统计](search/distribution.csv) · [入选参数](search/picks.csv)
- **扩大买卖范围**。额外折让两边各 0、5、10、20、30、40 bp，领涨期 4–8、突破期 2–6 天，突破跟踪 0–4%，平静提价关或 10–60 bp 的六种价期搭配。94,500 个单仓逐一评估，按模板、两支期限和两支报价区间取代表。注册制后留下 303 个代表，左侧 5% 至 95% 每 5% 一档，完整配对 869,307 个位置。此处只交叉代表，未交叉全部扩展单仓。原 W/K、W/G、G/K 另试自然漂移、逆波动、下行、最小方差和动量分配，观察窗为 121、242、484 天。[扩展约定](EXPANSION.md) · [长回撤](GUARD_PLAN.md)
- **预算与分散**。注册制后 1,296 个仓位与买卖模板、7,552,440 个配比位置。另对 112 个不同历史和基础预算账户做 55,944 个位置。分支独立与深压价先比较 2,016 个单仓，再取 124 个代表共 68,634 个位置。持有同股的两边不计为不同持仓。补充仓只存在于原均衡对照。[仓位约定](SIZING_PLAN.md) · [分支约定](SEPARATION.md)
- **卖出和市场状态**。领涨退出扩展为 12 个触发规则与 5 个期限中心，再与 4 套风险和 3 套交易参数组合，720 个账户、2,329,560 个配比位置。高板防守 72 个账户、48,564 个位置。动态配比考虑 10 个搭配、81 个信号及固定比例共 32,450 个位置。频次加测六种搭配、1 至 20 日及 30、40、60 日等窗口。各阶段复用相同市场，不能把试验次数相加当成独立样本。[提前触发](EARLY_EXIT.md) · [卖点](EXIT_PLAN.md) · [防守](DEFENSE_PLAN.md) · [资金切换](ROTATION_PLAN.md) · [频次](FREQUENCY_PLAN.md)
- **时间与反证**。用 2017–2022、2023-04-10 至 2024 年末、同起点至 2025 年末训练，分别于 2023-04-10、2025 年初、2026 年初更新。旧仓保留信号时卖法和原有逐笔历史，不能把年末未知平仓结果用于选择。另列主段全样本、2020 年起、2025-01-16 起和早期压力。已知结果后新增的方案与压力测试均记录在案。[多重检验](INFERENCE_PLAN.md) · [中断](OUTAGE_PLAN.md) · [候选冻结](FINAL_PLAN.md) · [持有期](ATTRIBUTION.md) · [单侧压力](SEQUENCE_PLAN.md)

## 已核对与仍缺的证据

[前序档案比较](accounts/validation.csv)涵盖 644 条年度汇总、1,774 个逐日记录和 443 条成交，浮点差异小于 5e−11。主阶段 76 组逐日截断覆盖 119,618 个截止日比较，另有 27 组训练期物理截断。动态配比每个重点候选 887 个账户前缀逐日核对。独立日账另按逐笔价格、交易顺序、现金和收益相互验证。完整复算仅表明在现有输入与假设下可重复。历史公告何时真实可读、每一次晨核是否按时、券商排队成交和未触及的未来区间都不在此证明范围。
