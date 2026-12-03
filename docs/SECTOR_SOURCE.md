# 板块口径来源（国金证券板块通道）

> 最后更新：2026-11-12 · 本文只描述**数据口径与工程边界**，不含任何板块评价、优选或配置建议。
> 定位：`docs/STATUS.md` 讲"系统现在怎么跑"，本文讲"板块这一层从哪来、能覆盖多少、接没接进选股"。

---

## 一、为什么单独加这一层

项目原有数据全部绕"消息"转（快讯 / 公告 / 研报 / RAG），题材侧只有一个口径：
**同花顺概念指数**（88x/86x 段），由 `quant.news.theme_map.THS_VERIFIED` 钉死，
再用 `quant.ths_concept.resolve.resolve_pinned` 逐次校验、fail-closed。
它解决了"同一个题材名落到不同指数"的问题，但留下三个结构性缺口：

| 缺口 | 现状 | 后果 |
|---|---|---|
| 没有层级 | 同花顺 1604 个概念之间无父子关系 | 回答不了"这条消息落在哪个大行业" · **本期判定：不需要，不投入**（2026-11-12 用户口径） |
| 概念成分无历史 | `ths_member` 只有当前快照、无 `in/out_date` | 前视偏差无法修（README「前视偏差」= 无法修） |
| 热度只有一个源 | 题材进池只看 `MIN_LIMIT_UP`（涨停家数） | 没有第二个独立口径可交叉，判错无从发现 |

国金板块口径是 **申万一级(HZ) / 二级(HY) 行业 + 概念(GN)**，随技能包附带一张
静态白名单：`gjCode ↔ 板块名 ↔ 同花顺行业代码(S1101…)`。
这是一张**现成的跨源对照表**，补的是第 1、3 个缺口的口径基础。

---

## 二、落盘资产与口径凭证

| 路径 | 内容 | 凭证 |
|---|---|---|
| `data/sector/block_whitelist_20261016.json` | 国金板块清单快照，**162 条** | 15,989 字节 |
| `data/sector/block_whitelist_20261016.vintage` | sidecar：sha1 / 来源 / 抓取日 / 计数 | `sha1=6da7aaf3c817…` |
| `data/sector/<YYYYMMDD>/raw_*.json` | 网关原始返回，**原样**不裁剪 | 文件名含时间戳 |
| `data/sector/<YYYYMMDD>/norm_*.json` | 归一产物 | 配 `.fingerprint`（冻结） |

结构分布（实跑 `python -m quant.sector.guojin_blocks --coverage`）：

| 级别 | 条数 | 说明 |
|---|---:|---|
| 一级（HZ） | 31 | 申万一级行业，如 `HZ0006.BK 电子` |
| 二级（HY） | 131 | 申万二级行业，如 `HY0024.BK 半导体` |
| 概念（GN） | **0** | **白名单不含概念板块** |

> ★ 快照纪律：更新只能**整份替换 + 文件名带新 vintage**，不允许原地改条目。
> 否则历史报告里的板块名无法回溯到当时的清单 —— 这与成分快照必须带 `.vintage`
> 是同一条纪律（`.gitignore` 只忽略 `data/backtest/cache/` 与 `data/daily/*.json`，
> 本目录**应当入库**）。

---

## 三、对照覆盖率（实算，非估计）

`quant.sector.guojin_blocks.cross_check_themes()` 对 `THS_VERIFIED` 里的全部题材名
做**名称级**比对（只允许"完全相同"或"仅罗马数字后缀不同"两档）：

| 指标 | 数值 |
|---|---:|
| 参与比对题材数 | 128 |
| 命中 | 18（14.06%） |
| — 完全相同 | 12 |
| — 仅罗马数字后缀不同 | 6 |
| 未命中 | 110 |

命中的 18 个：中药、保险、光伏设备、军工电子、化妆品、医疗器械、医疗服务、半导体、
基础建设、多元金融、家用电器、影视院线、房地产、游戏、白色家电、白酒、证券、银行。

**结论要照着这个数字说**：国金板块口径**只覆盖项目题材池的约七分之一**，
因为项目题材以概念为主（低空经济 / 固态电池 / CPO / 数据要素…），
申万行业里没有同名项。未命中一律 `ok=False` + 原因，**不做语义近似、不做模糊扩写**
—— "医药→医药电商""芯片→存储芯片"就是这么错出来的。

---

## 四、能力与本次实测（2026-11-12 收盘后）

| 能力 | 国金工具 | 本次结果 | 边界 |
|---|---|---|---|
| **板块行情** | `block_analysis_data.result.quote` | ✅ 实时快照：涨跌幅 / 成交额 / 换手率 / 主力净流入 / 涨跌家数 / 涨停家数 / 总家数 | 板块代码仅 HY/HZ |
| **板块诊断** | `block_analysis_data` | ✅ **22/22 字段齐备**（2026-11-12 实测 `HY0024.BK`） | 含日/周/月 K、财务、技术、估值分位、融资余额、研报、新闻 |
| **板块核心个股** | `block_core_stocks` / 诊断内含 `stockList` | ✅ 5 条（`block_core_stocks`）；诊断内 `stockList` 另带 score、营收/净利排名、机构持仓比、日均成交额 | 仅申万 HY/HZ |
| **板块热度（标签）** | `block_analysis_data.result.blockHotType` | ✅ 三档固定枚举：`市场主线 / 短期热点 / 近日大涨`（半导体本次为 `["近日大涨"]`） | 空数组=当日未给标签，不补默认值 |
| **板块热度（榜单）** | `block_ranking` | ❌ **5 次**调用均 `code=0` + `result=[]` | 文档口径含 `SecHotScore` 热榜分数、`AmountFactor` 额能、3/5/10 日涨幅 |
| 板块异动 | `block_signal_report` | ⚠️ 本次**未探针** | 含分时异动 + 龙头 Top1~3 + 一级/二级 + 父板块 |
| 板块亮点 | `block_investment_highlight` | ⚠️ 本次**未探针** | 与诊断同源字段 |
| 快照行情（个股） | `stock_realtime` | ✅ `000001.SZ` → 1 条 | 快照级，**无逐笔/委托队列** |

**"热度"要说清是哪一个**：能拿到的是**热度标签**（`blockHotType`，三档枚举，在诊断接口里）；
拿不到的是**热度榜单**（`block_ranking` 的分数与排名）。两者不是一回事，
不要把 `hot_news`（资讯热度）当成板块热度。

「未探针」与「无数据」是两件事，`GuojinAdapter.probe()` 里逐条分开写，
自检项 `国金板块·未探针能力不得声明 ok=True` 会锁住这条纪律
（对应 pandadata/caihui 的假绿旧事故）。

### 关于 Level 2 数据

本项目通过国金 MCP 能拿到的是**快照级**行情（`Last/Open/High/Low/Volume/Amount/VWAP/
TurnoverRate/MainInflowAmount/MainOutflowAmount/MainNetInflowAmount/PE_TTM`）与
`moneyflow_judgment` 的**逐日**资金异动（大单流入流出、龙虎榜前 5 买入、两融余额、
大宗交易折溢价、成交额倍数）。
**拿不到** Level 2 的逐笔成交、委托队列、十档盘口 —— 已接入的国金工具列表里
没有 tick / orderbook 类接口。因此"有 Level 2 权限"目前**不能**转化为项目可用数据，
需要国金另行开放对应接口；在此之前不要用快照字段拟合 Level 2 语义（那是自欺）。

---

## 五、为什么不接进选股主链路

| 理由 | 说明 |
|---|---|
| 覆盖不够 | 概念题材 0 覆盖，接进去会让绝大多数题材直接落空 |
| 口径不同源 | 题材→行业会改变候选宇宙与排序键，属策略侧口径改动，须先回测取证（纪律 17/18） |
| 静态清单不是 PIT | 白名单是清单快照，不含成分 `in/out_date`，补不了前视偏差 |

⇒ 定位与 `quant.ths_concept.registry`（一票多标签）一致：**纯新增信息层**，
供报告、诊断、交叉校验使用。哪天真要接主链路，按纪律先出回测证据。

---

## 六、怎么用

```bash
# ① 看快照结构与覆盖率
E:/anaconda3/python.exe -m quant.sector.guojin_blocks --coverage
E:/anaconda3/python.exe -m quant.sector.guojin_blocks --cross
E:/anaconda3/python.exe -m quant.sector.guojin_blocks --name 半导体

# ② 取数三步（Python 登记 → Agent 调 MCP → 回收归一）
E:/anaconda3/python.exe scripts/fetch_guojin_sector.py enqueue --kind core --code HY0024.BK
E:/anaconda3/python.exe scripts/fetch_guojin_sector.py collect --rid <RID> --raw <原始返回.json> --kind core --code HY0024.BK
E:/anaconda3/python.exe scripts/fetch_guojin_sector.py status

# ③ 通道体检（国金条目会出现在报告里）
E:/anaconda3/python.exe -m datahub.registry
```

归一产物字段口径：`block_return_t1` / `amount_t1` / `financial_t1` 后缀带 `_t1`
的均为 **T-1 口径**（国金字段说明逐条标注），`quote` 为实时快照 ——
两者不可混算，也不做任何二次推导。

---

## 六·五、给系统用的数据形态：特征面板

`scripts/snapshot_block_features.py` 把当日已落盘的 `norm_diagnosis_*.json`
合成一张**一行一板块**的表：

```
data/sector/<YYYYMMDD>/features_<YYYYMMDD>.json (+ .fingerprint)
```

| 列组 | 列 | 口径 |
|---|---|---|
| 标识 | `gj_code` / `name` / `level` / `block_type` | 静态 |
| 热度 | `hot_type`（三档枚举，可空数组） | 当日标签 |
| 行情 | `pct` / `amount` / `turnover_rate` / `main_net_inflow` / `rise` / `fall` / `total` / `limit_up` | **实时快照** |
| 板块收益 | `limit_up_cnt` / `max_consecutive` / `ret5d_pct2y` | **T-1** |
| 分位 | `turnover_pct2y` / `mv_pct2y` | **T-1** |
| 财务 | `net_profit_growth` / `oper_rev_growth` | **T-1**（最新报告期） |

**表是"数据"，不是"结论"**：`meta` 里固定写死
`ranking/scoring/filtering/signal = none`，即不排序、不打分、不筛选、不产出买卖信号；
行序只有**代码字典序**（确定性，不代表强弱）。缺数值写 `null`，**绝不填 0**
（`limitUpCnt=0` 是"确实没涨停"，`null` 是"没拿到"，混同会错杀板块）。

> 怎么用这张表、设什么阈值、和哪些因子组合 —— 属于使用者系统的规则，
> 本层不代设。自检 `国金板块·面板声明不排序/不打分/不筛选/不出信号` 锁住这条边界。

## 七、相关文件

| 文件 | 职责 |
|---|---|
| `quant/sector/guojin_blocks.py` | 板块对照层（代码↔名称↔THS 代码、交叉对照） |
| `datahub/adapters/guojin_adapter.py` | 国金板块通道适配器 + 探针 |
| `scripts/fetch_guojin_sector.py` | 取数三步 CLI（登记/落盘/归一封存，支持 `--codes` 批量） |
| `scripts/snapshot_block_features.py` | 单板块产物 → 一行一板块的特征面板 |
| `scripts/selftest.py::_guojin_sector_checks` | 17 项回归断言 |

⚠️ 本文档与其中所有数据只描述口径与工程状态，不构成投资建议。
