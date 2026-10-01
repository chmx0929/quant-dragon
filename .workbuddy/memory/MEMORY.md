# quant-dragon 项目记忆（长期）

> 只放「跨会话必须记住、否则会重复踩坑」的硬规则。日常流水见 `YYYY-MM-DD.md`。
> 详细推导与事故复盘见 README §2.8b / §2.8b-1 与 `.workbuddy/memory/2026-10-01.md`。

## 1. 运行环境（硬性）

- **跑任何数据/回测脚本必须写全 `E:/anaconda3/python.exe`**。托管 Python 的 pandas 被
  Windows 应用程序控制策略拦截（`应用程序控制策略已阻止`），**重装无效**；bash 裸 `python` 命中托管版。
- 长任务写日志到**项目内**路径（`data/backtest/*.log`），不要用 `/tmp`；预计 >2 分钟用后台跑，
  不要套 `| tail -n`（憋输出到 EOF）。**后台 `nohup &` 会在轮次结束时被回收** ⇒ 改前台 + `timeout` 分块。

## 2. 不可违反的设计纪律（README「## 7」为全文）

1. **fail-closed**：题材不在启动/发酵期 → 不给买入推荐。
2. **可下单闸门 = 风险预算，不是盈亏比**：止损距离 ≤ `MAX_RISK_PCT`(30%) 且止盈距离 ≥
   `MIN_REWARD_PCT`(10%)。**旧 `rr_ratio>=2.0` 已废弃**（实测胜率随 rr 单调下降，旧门槛恰拦掉
   表现最好、占样本 73% 的那档 ⇒ 线上长期 0 推荐）。`rr_ratio` **只作展示**，不得作排序键。
3. **无未来函数**；报告「已知局限」章节必须如实写。
4. **任何回测结论都要过可交易性约束**，理想口径只作上界。
5. **抽样只用 `quant.screen.sampling.stable_sample()`**，全项目只允许一份实现，
   禁止 `list(set)[:k]`（字符串哈希每进程随机化）。
6. **候选排序不得使用未验证的打分**（实测按分数 Top-N 是**负增量**）⇒ 线上用确定性抽样，
   `candidate_score` 只作解释标签。**分数可以展示，不可以用来选。**
7. **`sort`/`sorted` 若 key 可能并列，必须带唯一确定 tiebreak**（`ts_code` ✅，`id()`/`hash()` ❌）。
   验收：`PYTHONHASHSEED=1` 与 `=999` 各跑一次，除 `generated_at` 外逐位一致（**同进程重跑测不出来**）。
8. **止损不是默认风控**。固定百分比止损有害（与「低吸」买点结构性冲突）。任何止损设计
   都要**先回测证明正增量**。线上低吸用 `entry_mid − 6×ATR`（`levels.STOP_ATR_MULT`），
   结构位降级为参考位，**未经样本外验证**。**★ 2026-10-01 修正：`stop_atr_mult=None` 会回退
   默认 6×ATR ⇒ `None` ≠ 「不设止损」（只有 `<=0` 才是）。网格标签 `stop无` 曾与 `stop6` 逐位
   一致 ⇒「不设止损」从未被测过。** 修复后：`stop6` +146.74% vs `stop无` +101.57%（池1仓10），
   但全网格 12 档 **Δ 4 正 8 负且变号** ⇒ **止损不是稳定正增量**。
9. 改过分类器/筛选器后，`data/stages/`、`reports/`、`data/live/` 必须**重跑**。
10. **落盘派生物必须带「口径指纹」，不为旧格式做兼容**。缓存名/指纹必须含**全部会改变内容的
    开关**（几何 / 池大小 / 阈值 / 天数 / **题材来源**）；命中时比对指纹，**不得只看「文件存在+条数相等」**。
    事故：`plan_orders.pkl` 结构止损年代写的，改代码后仍命中 ⇒ 结论从「全亏」翻到「全正」。
11. **回测与线上共用的常量必须同源引用**（`PP.MAX_HOLD` = `levels.MAX_HOLD_DAYS`；
    `compute_levels` 被线上 `plan()` 与所有回测脚本共用）。
12. **口径变更必须重跑全部比较对象，结论连着口径一起报告**。不要把「在某一口径下最好」
    写成「最好」（实测池 1→3 只/题材时名次整体翻转）。
13. **`--date` 不许硬编码默认值；跑报告前必须过「数据新鲜度门」**。统一走
    `config.settings.resolve_trade_date()`；`build_playbook` 内置 fail-closed 门（判据是**真实数据终点**），
    不通过拒绝出报告（退出码 3），`--allow-stale` 是唯一逃生口。只读体检
    `python -m scripts.check_freshness --date YYYYMMDD`。过期修法顺序**不可颠倒**：
    `limit_up.engine` → `theme_pick` → `build_playbook`。
14. **★ 消息驱动选股（用户初衷）**：项目要的是「**因为政策/利好触发选股**」。链路
    `theme_map.build_map`（政策门槛三通道 + 噪声过滤两道 + 题材名白名单）→
    `theme_pick.resolve_themes`（ladder ∪ 消息，**消息题材优先**）→ `candidate.screen`（**仍是纯量价**）→ `levels`。
    - **★ 分层层定稿：消息只做题材发现，能否买一律走量价闸门**（须当日涨停）。
      `strong_relax` **默认 `False`**，放行改显式 `--strong-relax`（标注「未经验证的激进路径」）。
      依据：样本外 A/B 6 配置 Δ(B−A) **4 正 2 负、无单调性** ⇒ **无统计证据**。
    - **政策工具词必须短语化**（裸 `利率`/`国债`/`交易费` 会误命中行情播报）。
    - **跨源重复必须去重** `_dedup_key`（去非中文取前 16 字；一条转载曾使 count 虚高 9 倍）。
    - **题材名必须过白名单 `THS_VERIFIED`**（写错**不报错**，静默作废该题材）。
      `THEME_ALIAS` 归一化（「房地产开发」→「房地产」）。
    - **★ 历史回补**：`pro.news()` 是滚动窗口不可回补；**`pro.major_news(start,end,offset,limit)`
      可回溯到 2024**。★ **必须带时间后缀** `"YYYYMMDD HH:MM:SS"`（纯日期**静默返 0 行**）。
      产物 `scripts/backfill_news.py` → `data/news/backfill/`（隔离）。两通道**题材集合一致、
      回补条数偏低** ⇒ 只读定性「会不会有增量」。
    - 回补 `category` **不得一律标 `policy`**（会让门槛第三通道恒真，「降息…大跳水」行情播报混入
      ⇒ 结论从 −9.15pp 翻到 +6.67pp）。`--reclassify` 可就地重标。
    - **预期/未然语气过滤**：`EXPECTATION_WORDS` ∧ 未命中 `POLICY_SETTLED` → 剔除；
      `_NOT_SETTLED` **必须并入 `has_expect`**。
    - ⚠️ **`DOMAIN_MAP` 触发词必须排除「常规操作」**（每日逆回购 ≠ 货币宽松，曾 221/241 天误触发）；
      `_FOREIGN_SUBJECTS` 需覆盖境外央行（已补 15 个）。
15. **★ 交付件口径自洽必须机器校验**（2026-10-01）：单元自检再多也抓不到跨模块矛盾。
    `scripts/smoke.py` 用**冻结产物**做端到端断言 + **确定性锁**（离线重算 `build_orders`
    与冻结 JSON 逐位比对）。**首次运行就抓到交付件自我矛盾**（见 §3）。
16. **★ 执行假设必须显式检验，且分清「我算错了」与「我依赖什么」**：任何收益数字都建立在
    一组成交假设上。`scripts/backtest_exec_reality.py` 给 V0~V4 五变体。
    **表述纪律**：缺省口径若机制上成立，就不能写成「偏乐观」，要写成「收益来源被定位」。
17. **★ 无人值守任务必须有心跳与失败告警**：最危险的失败是**静默失败**与**漏跑**。
    判据是「每步是否被显式登记为 ok」，不是「文件是否存在」。
    `scripts/daily_guard.py`（`--begin` / `--step ok|fail|skip` / `--check`，退出码 1 = 需告警）。
    ⚠️ 本机 Agent 邮箱**未开通** ⇒ 邮件降级为 ALERT 行 + `data/live/ALERTS.md`。
18. **★ 回测 universe 无 point-in-time ⇒ 绝对收益一律降级为相对结论**：`ths_member`
    **无 in_date/out_date**，用当前成分套历史（下界 2.45%）。对外数字必须带免责。
    **改 plan/缓存内容必须同时改指纹**：`backtest_plan_portfolio.PLAN_SCHEMA` 必须 +1
    （已从 1 → 2，因为 plan 新增 `buy_low`），否则旧缓存静默命中、新逻辑变**空操作**。
19. **★ 不得以「口径更自洽」为由改动止盈/止损的基准价或买卖点几何**：
    挂单挂在买区**上沿**（成交价 ≈ `buy_high`）、止盈却锚在**中点**，看起来是缺陷，
    实际是**净正贡献** —— 中点比真实成交价低 `w/2` ⇒ 止盈近一点、**止损也远一点**，
    而**止损才是本策略的弱项**。实测把它「改对」成按挂单价算（`zone_ref="high"`）后
    收益 `+146.74% → +28.04%`、胜率 `68.0% → 49.5%`。
    ⇒ **买区/离场几何的参数化默认值即定稿值，任何偏离都要先回测证明正增量。**
20. **★ 「优化」必须交代代价，不能只报最好的一头**：`Spearman(跳空依赖度, 收益) = −0.779`
    ⇒ 「收益」与「对跳空成交的依赖度」高度同向。任何「压低穿透占比 / 降低接飞刀依赖」
    的改进都必须**同时报出收益代价**，否则等于把策略的收益来源当脏数据删掉。
21. **★ 环境/基准类判据缺数据必须 fail-closed，不得静默落到最宽松档**（Round 3，2026-10-01）：
    `env_gate` 旧写法 `bear = bool(env) and (...)` 在 `env == {}`（取数失败 / 窗口不含该日）时
    返回 `False` ⇒ 直接落 **`attack`（20 笔/100% 仓位，最激进档）**。
    **「判据取不到数」绝不能被解释成「判据不成立」。** 现已加 `env_missing` 判据 +
    `ENV_STALE_MAX_DAYS=15`（容忍周末/长假/09:00 跑时行情未收盘），并进 `checks` 表可见。
    同理适用于基准、成本、涨停家数等一切「缺失即可放行」的判据。
22. **★ 报告正文的结论数字必须从产物现算，不得硬编码**（Round 3）：
    `build_playbook` 第七节曾逐字写死 `+87.20%/+16.59%/+27.51%/8/16/14.73%` ——
    隐蔽在于**报告一边展示新扫参表、一边引用旧口径数字**。现统一走 `_sweep_stats()`
    （含 `_bench_mdd()` 兜底：读 `portfolio_*_<end>.json` 的 `benchmark.max_drawdown_pct`，
    ⚠️ 注意 sweep `window.start` 是**首个交易日**、CLI `--start` 是自然日，**不能拼精确文件名**）；
    取不到显示「—」（fail-visible），**绝不回退旧数字**。
    同类：**输入文件选择不得用 `st_mtime`**（换文件系统即变序）；**排序不得依赖上游行序**
    （见纪律 7；`candidate.rank_candidates` 已带 `ts_code` tiebreak）。
23. **★ 仓库根目录不放可执行脚本；不写「就地补丁脚本」**（Round 3）：
    3 个已入库的 `.patch_*.py/.refee.py` 用**绝对路径改写正式源码且无幂等保护**，
    重跑会重复注入。已 `git mv` 到 `.archive/20260930/oneoff/`（带 NOTE.txt），
    `.gitignore` 已加 `/.patch_*.py` 等规则。同类需求请**直接改正式文件**。
    回测缓存统一走 `quant/backtest/cache.py` 的 `dump_pickle/load_pickle`（**失败不静默**）；
    清理走 `scripts/prune_cache.py`（**默认 dry-run**，排序键 `(end↓,start↑)` 保留最新最宽那份）。

## 3. 交付约定

- 报告：深色主题自包含 HTML → `reports/<name>-<YYYYMMDD>.html`，**必须带「已知局限」章节**，
  末尾 `<footer>` 声明「不构成投资建议」。结果 JSON 落 `data/backtest/`；报告脚本**复用**
  `build_portfolio_report.CSS/_svg`。
- **对用户交「动作清单」，不交「相对性研究结论」**：买什么/什么价/止损止盈在哪/买多少/
  总仓位上限/触发什么就不买 → `scripts/build_playbook.py` → `reports/playbook-<date>.html`。
- **`--capital 0`（默认）= 不考虑本金**：只给价位与风险/收益距离，不输出股数金额（用户明确要求）。
- 出报告前先跑 `scripts/check_freshness.py`。交付前 `present_files`。改任何模块后跑
  `scripts/selftest.py`（当前 **467 项**）+ `scripts/smoke.py --date <date>`（**33 项**，端到端）。
- ★★ **`config.settings.resolve_trade_date()` 返回的是元组 `(date, 来源说明)`，不是字符串**。
  必须 `date, src = resolve_trade_date(x)` 或 `resolve_trade_date(x)[0]`。
  2026-10-01 一天内踩了两次：`snapshot_members.py` 把元组拼进文件名
  （`ths_('20260930', '用户指定').json`，**已进每日任务 ⇒ 会天天产生垃圾文件且互不覆盖**）、
  `live_today.py` 把元组塞进 `args.date`（报「未找到 <元组> 的候选池」）。
  ⚠️ **「语法+导入通过」抓不到这类错误，只在真正执行时炸** ⇒ **新增脚本必须真跑一次**；
  selftest 已加锁（合法写法只有元组解包与 `[0]` 两种，覆盖 11 个脚本）。
- ★ **交付件里「上限」与「清单规模」必须显式对齐**（2026-10-01 事故）：默认 `--capital 0` 下
  `orders.rows[].w_pct` **恒为 0** ⇒ 报告曾输出「清单合计 0% → 未触顶 → 按清单全下」，
  而头部写「最多并发 10 笔」、清单 13 行。修法是 `build_playbook.compute_budget()` →
  playbook JSON 的 `budget` 块，**报告文案与 smoke 共用同一份判据**。`orders.rows` 不动
  （故结算与回测不受影响）。

## 4. 关键结论锚点（改前先看依据）

- ★★★ **组合层 ≈ 买入持有上证 —— 而「+146.74%」是选出来的第 1 名，不是预期收益**。
  **写任何结论都必须把「中位数」与「最好值」摆在一起**，否则读者会把最好值当前提。
  同源 96 组合（`main_path_grid_news_curves.json`）按挂单池分组，基准 `benchmark_index_pct`
  = **+29.70%**：

  | 挂单池 | 组合数 | 最好 | 最好回撤 | 最差 | **中位** |
  |---|---|---|---|---|---|
  | 1 只/题材 | 32 | **+146.74%** | 16.63% | −0.83% | **+34.92%** |
  | 3 只/题材 | 32 | +108.24% | 20.72% | +15.10% | **+29.35%** |
  | 5 只/题材 | 32 | +97.63% | 23.04% | −1.65% | +28.03% |

  ⇒ **每档中位都 ≈ 基准**（旧结论「16 观测中位 +27.5% vs 上证 +29.31%、跑赢 8/16」与此**一致**）。
  **不要承诺超额收益，价值在亏损上界。**
  - ⚠️ **线上口径缺口（未修）**：`playbook` 的 keep 10 只覆盖 5 题材 = **2.0 只/题材**，
    而回测定稿是 `plan_per_theme = 1`。`build_playbook` **不过滤候选数**（只做 `max_pos` 截断）
    ⇒ **照单全下 ≈ 池3档（最好 +108.24%、中位 +29.35%），拿不到 +146.74%。**
    要对齐定稿需改成「每题材只挂 1 只」（确定性抽样，纪律 6）。
  - ⚠️ **主路径的止损在样本内从未触发**（`tp6/stop6` 与 `tp6/stop无` 逐位一致）
    ⇒ 回撤 16.63% 是「止损从未生效」下取得的，**该风控环节未被样本检验**。
    （与 `stop_stress.py` 的「95 笔触发 23 次」不是一回事 —— 那是**结构止损**口径。）
  - **收益逐年衰减**：2024 **+67.8%** / 2025 **+37.48%** / 2026 **+7.54%**；
    同源网格第一在 2026 年**回吐 −19.63%**。
- ★★ **不存在最优离场几何**（池 1↔3 名次整体翻转）。线上 6.0/6.0/120 是**定稿值**不是**最优值**。
- ★★ **主路径定稿**：`tp6/stop6·120日` + **挂单池 1 只/题材** + **仓位上限 10**（同源口径
  `--news-dir data/news/backfill`）：全期 **+146.74% / 胜率 68.0% / 回撤 16.63% / 100 笔**
  —— **同时是收益率第一与回撤最小档**。样本外 OOS **+17.26%**（纯量价同组仅 +0.09%）。
  - **不采用「收益率第一」作选型依据**：单次留出冠军 IS +136.14% → **OOS −15.95%**，
    `Spearman=−0.274`；选型靠**结构稳健 + 一次人工风险偏好判断**。
  - 滚动 12 月窗口：主路径 **22/22 为正**（最差 +13.69%、中位 +54.38%）。
  - **不推翻**「不存在最优几何」，只是在既有几何下选池与仓位。
  - **★ 全窗口同源（398/666 日有政策消息）与部分同源结果完全一致** ⇒ 结论对消息覆盖率不敏感。
  - ★★ **收益高度依赖「接飞刀」**（P2-H，2026-10-01）：110 次成交中 **46 次（42%）** 发生在
    **开盘跳空跌破整个买区**（`open < buy_low`）的日子。剔除后 **+146.74% → +56.31%
    （Δ −90.43pp）**、回撤 16.63% → **33.09%**、胜率 68.0% → 59.2%。
    ⚠️ **表述纪律**：原口径**不算错**（买单是前一交易日预挂的可成交限价单，跳空低开会以开盘价成交），
    正确说法是「**收益来源被定位：依赖接飞刀**」，**不是**「原口径偏乐观」。
  - **策略容量 ≈ ¥1,546 万**（P2-I）：¥100 万参与率中位 0.0647%、max 0.239%；
    ¥1000 万中位 0.655%；按「参与率 ≤1%」反推。¥1000 万硬钳制 1%（32 笔）⇒ −9.77pp，
    回撤几乎不变 ⇒ 千万级不是主要约束。
- ★★ **买区几何不存在更优解**（Round 3，2026-10-01，用户要求「改成买区优化」）：
  **18 个配置（Z 改买区几何 7 / W 改买区↔执行口径挂钩 6 / R 扫止盈基准价位置 5）
  无一能改善主路径** —— `Z0` 现口径 **同时是收益第一、回撤最小、胜率最高**
  （+146.74% / 16.63% / 68.0% / 穿透 30.0%）。
  - **基准价曲线单峰**：`zone_ref` 0.00→1.00 收益 `31.89 → 79.99 → **146.74** → 71.02 → 28.04`
    ⇒ 峰值恰在现口径 0.50，**两侧方向不同的劣化**（上移 ⇒ 止损被抬高被扫；
    下移 ⇒ 止盈被拉向成交价、跳空浮盈空间缩掉）。**偏差是系统性的：99.77% 窗口存在「止盈税」`w/2`。**
  - **穿透占比与收益不可兼得**：能压穿透到 ≤25% 的只有 3 个配置，最好 **+56.97%（Δ −89.77pp）**；
    `Spearman(依赖度, 收益) = **−0.779**` ⇒ **P2-H 的 −90.43pp 不是可设计掉的口径瑕疵，
    而是策略的收益来源本身**。
  - ⚠️ 诚实边界：**单一窗口样本内寻优、无样本外验证**（但方向是「无任何正增量」⇒ 无过拟合空间）；
    「峰值恰在 0.50」**可能是巧合**；穿透判据只覆盖「开盘即穿透」，日内跌破又收回未统计；
    成交价模型理想（无滑点/无排队）⇒ 依赖度是**乐观口径**。
- ★★ **过拟合检验**（P0-C）：**PBO = 0.184**（<0.2 ⇒ **选参过程稳健**）但 **DSR ≈ 0.0**
  且对 N 稳健（`{3: 0.349, 8: 0.009, 20: 0.0001, 96: 0.0}`）⇒ **不显著，无法排除「选择是运气」**。
  纯量价对照一致（PBO 0.159）。⇒ **不宣称统计显著**，选型依据是结构稳健 + 人工风险偏好。
- ★★ **组合层动态仓位全部是负增量**（P2-6）：状态映射 20/10/5 = +53.31%、二值 20/5 = +57.31%、
  反向 5/10/20 = +20.09%，**全部远低于固定 10 的 +146.74%**，回撤全面恶化、胜率 68%→56~57%。
  ⇒ §2.9 `ENV_POLICY`（进攻20/中性14/防守10）是**人工风险偏好，未经回测证明**。
- ⚠️ **成分股前视偏差 — 已量化**（P0-A/B）：`ths_member` 字段只有 `ts_code/con_code/con_name`
  ⇒ **无 in_date/out_date ⇒ 同花顺概念无法 PIT**（申万 `index_member` / `index_member_all` 有，可 PIT）。
  40 题材 / 4158 成员中 **102 只（2.45%）`list_date` 晚于回测起点** = **可证明的下界**；
  窗口内退市 **102 只**（全历史 339）⇒ 幸存者偏差**同根因**。
  ⚠️ `stock_basic(list_status="L")` 在本项目**只做名称/行业字典**（`ctx.nmeta`），**不是 universe 过滤器**。
  可疑题材 `新股与次新股`（41/41 次新）**建议剔除**。治本：`scripts/snapshot_members.py` 每日快照。
- ⚠️ **止损压力测试**：95 笔中触发 23 次，MAE 中位 −12.11%、6×ATR 敏感度 16.8%
  ⇒ 6×ATR 是**宽止损**，真问题是**触发时已亏约 −30%**。
- 样本外：**反复重选是负贡献**（每窗重选 +21.8% < 选一次 +45.81%）；4 维度 6 窗 100% 一致
  ⇒ **用结构结论定配置，一次定死**。
- 线上定稿几何：止盈 `entry_ref+6×ATR`（**一次性全清** `tp1_full`）、止损 `entry_ref−6×ATR`、
  兜底 120 日、结构位仅参考。挂限价单有效期 3 日，成交价 `min(open, buy_high)`，成交率 66.9%。
  ⚠️ **`entry_ref` 默认恒等于 `entry_mid`**（买区中点）；不要误以为它是成交价 —— 见纪律 19。
- **定时任务 `e4f5a7e4`：每交易日早 09:00**（`FREQ=WEEKLY;BYDAY=MO..FR;BYHOUR=9;BYMINUTE=0`）。
- ★ **缓存指纹铁律**：`_plan_cache_path` 必须含 `theme_sig`（题材来源）与 **`zone_sig`（买区几何）**，
  否则加 `--news-dir` / 改买区后仍命中旧缓存，结果逐位一致，
  **差点把「消息不生效」误判成「消息无效」**。

## 5. 关键路径

- 题材阶段 `quant/limit_up/stage.py`；编排 `engine/theme_pick.py`；线上取票 `scripts/low_absorb.py`；
  买卖点 `quant/screen/levels.py`。
- **消息驱动**：`quant/news/theme_map.py` + `theme_pick.resolve_themes`；
  回补 `scripts/backfill_news.py`；跨期 A/B `scripts/backtest_news_driven.py`；
  报告 `scripts/build_news_backtest_report.py`。
- **买区几何（Round 3）**：参数化在 `quant/screen/levels.py::compute_levels(zone=)`
  （6 个 `ZONE_*` 常量 + `zone_ref`，新增字段 `Levels.entry_ref`）；
  执行开关在 `backtest_plan_portfolio.simulate`（`order_px` / `anchor_to_fill`，
  **默认全 False ⇒ 逐位一致**）。三件套：
  `scripts/optimize_buy_zone.py`（18 配置寻优，默认**不剔除任何成交**）、
  `scripts/zone_parity.py`（**参数化等价性校验**，默认口径必须逐位不变）、
  `scripts/build_buy_zone_report.py` → `reports/buy-zone-<date>.html`。
- **主路径链**：`optimize_main_path.py`（三维网格，`--save-curves --news-dir`）→
  `validate_main_path_oos.py`（单次留出 + 滚动窗）→ `build_main_path_report.py`（9 章节）。
- **专家团补充回测**：`scripts/stop_stress.py`（MAE/ATR 敏感度）、
  `scripts/dynamic_position.py`（动态仓位，结论负增量）。
- **可执行层** `scripts/build_playbook.py`（`ENV_POLICY` + 固定分数仓位）；
  **新鲜度** `scripts/check_freshness.py`。
- 组合层回测 `scripts/backtest_portfolio.py`；挂单口径 `scripts/backtest_orderflow.py`；
  照单回测+几何扫参 `scripts/backtest_plan_portfolio.py`；样本外 `scripts/backtest_walkforward.py`。
- **★ P0-A/B 前视/幸存者** `scripts/member_audit.py`；**PIT 治本** `scripts/snapshot_members.py`
  （→ `data/member_snapshots/`，每日跑）。
- **★ P0-C 过拟合** `scripts/overfit_test.py`（`--grid data/backtest/main_path_grid_news_curves.json`
  → PBO + DSR，**numpy 向量化**；纯 Python 版会超时）。
- **★ P2-H/I 执行现实性/容量** `scripts/backtest_exec_reality.py`
  （V0 **必须**复现 +146.74% —— 这是口径一致性验收）。
- **★ P1-D 结算闭环** `scripts/settle_playbook.py`（→ `data/live/settlement.jsonl`，幂等）；
  **P1-E 心跳** `scripts/daily_guard.py`；**P1-F 冒烟** `scripts/smoke.py`。
- **★ Round 3 工程层（2026-10-01）**：回测公共层 `quant/backtest/cache.py`
  （`dump_pickle`/`load_pickle`/`cache_report`/`prune_cache`，**写盘失败不静默**）；
  缓存治理 `scripts/prune_cache.py`（**默认 dry-run**，`--keep N --yes` 真删）；
  环境闸门 fail-closed 在 `build_playbook._index_env(date)` / `env_gate` / `ENV_STALE_MAX_DAYS`；
  报告结论现算 `build_playbook._sweep_stats()` / `_bench_mdd()`（`LIVE_GEOM_LABEL` 必须与扫参 JSON 的 label 逐字一致）。
- 自检 `scripts/selftest.py`（**467 项**）；数据体检 `scripts/check_data.py`。
