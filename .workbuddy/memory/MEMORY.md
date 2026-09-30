# quant-dragon 项目记忆（长期）

> 只放「跨会话必须记住、否则会重复踩坑」的硬规则。日常流水见 `YYYY-MM-DD.md`。

## 1. 运行环境（硬性）

- **跑任何数据/回测脚本必须写全 `E:/anaconda3/python.exe`**。
  托管 Python（`C:\Users\chmx0\.workbuddy\binaries\python\...`）的 pandas
  被 Windows 应用程序控制策略拦截（`ImportError: DLL load failed ... 应用程序控制策略已阻止`），
  **重装无效**。bash 里裸 `python` 会命中托管版。
- 长任务写日志到**项目内**路径（`data/backtest/*.log` 等），不要用 `/tmp`；
  预计 >2 分钟用后台跑，不要套 `| tail -n`（会憋住输出到 EOF）。

## 2. 不可违反的设计纪律（README「## 7」为全文）

1. **fail-closed**：题材不在启动/发酵期 → 不给买入推荐。
2. **盈亏比门槛 2.0**，不达标给「观望」+ 等待价位，不硬凑。
3. **无未来函数**；报告「已知局限」章节必须如实写。
4. **任何回测结论都要过可交易性约束**，理想口径只作上界。
5. **抽样只用 `quant.screen.sampling.stable_sample()`**，全项目**只允许一份实现**，
   禁止 `list(set)[:k]`（字符串哈希每进程随机化）。
6. **候选排序不得使用未验证的打分**。本项目实测按分数取 Top-N 是**负增量**
   （3 源 × Top5/10/20 全为负且随集中度单调恶化）⇒ 线上已改确定性抽样，
   `candidate_score` 只作解释标签。**分数可以展示，不可以用来选。**
7. **任何 `sort`/`sorted` 若 key 可能并列，必须带唯一且确定的 tiebreak**
   （`key=lambda t: (-t[0], t[1])`；`ts_code` ✅，`id()`/`hash()` ❌）。
   验收：`PYTHONHASHSEED=1` 与 `=999` 各跑一次，**除 `generated_at` 外逐位一致**；
   **同进程重跑测不出来**。
8. **止损不是默认风控**。实测「固定百分比止损」有害（三仓位全负、回撤最大），
   机制是它与「低吸」买点结构性冲突（买短期弱势 vs 在弱势时卖出）。
   任何止损设计都要先回测证明正增量。**线上没有固定百分比止损**，
   用的是 `quant/screen/levels.py` 的 ATR/结构位（≈ `close − 2.4×ATR`），
   其有效性**尚未经样本外验证** —— 不要当成已验证的风控手段。
9. 改过分类器/筛选器后，`data/stages/`、`reports/`、`data/live/` 必须**重跑**，
   否则会出现「阶段表说不可买、候选池却标推荐」的自相矛盾。

## 3. 交付约定

- 报告：深色主题自包含 HTML → `reports/<name>-<YYYYMMDD>.html`，
  **必须带「已知局限」章节**，末尾 `<footer>` 声明「不构成投资建议」。
- 结果 JSON 落 `data/backtest/`；报告脚本一律**复用** `build_portfolio_report.CSS/_svg`。
- 交付前 `present_files` 展示。改任何模块后跑 `scripts/selftest.py`（当前 139 项）。

## 4. 关键结论锚点（会被引用，改前先看依据）

- 逐笔算术均值 ≠ 资金账户几何均值，差 `σ²/2`。σ≈10% 时门槛 **0.5pp**；
  单笔优势只有 0.2pp 量级 ⇒ **结构上不可能赚钱，跟选股准不准无关**。
- 线上主推路径（低吸）**有效**（B2 vs A，t = −18.88）**但多出的 4 条约束与打分函数零增量**。
- 组合层：72 配置仅 4.2% 跑赢买入持有上证，中位亏 39.3% ⇒ **不投入真金**。
- 样本外（walk-forward）：**反复重选是负贡献**（每窗重选 +21.8% < 选一次 +45.81%）；
  候选源/题材敞口/止损/环境开关 **4 维度 6 窗 100% 一致**（结构结论），
  只有「最大持仓」是噪声维度。⇒ **用结构结论定配置，一次定死。**
- ⚠️ 存在**成分股前视偏差**（`ths_member` 用当前成分套历史）⇒
  **绝对收益不可信，只有配置间的相对结论可用**。

## 5. 关键路径

- 题材阶段：`quant/limit_up/stage.py`；编排：`engine/theme_pick.py`
- 线上取票：`scripts/low_absorb.py`；买卖点：`quant/screen/levels.py`
- 组合层回测：`scripts/backtest_portfolio.py`（`--diag-only` 可秒级自查）
- 样本外：`scripts/backtest_walkforward.py`
- 自检：`scripts/selftest.py`；数据体检：`scripts/check_data.py`
