# 因子构建与有效性评估流水线（2026-11-12）

> 本文描述**现在**的因子是怎么算出来、怎么验的。
> 历史实验结论与收益数字仍在 [`FACTOR_LIBRARY.md`](FACTOR_LIBRARY.md)；
> 2026-11-12 的候选数据全量体检见 [`FACTOR_EXPANSION_20261112.md`](FACTOR_EXPANSION_20261112.md)；
> 本文只管「口径与代码」，两者冲突时以本文 + 代码为准，并应即时修文档。

## 〇、一句话结论

因子从「脚本里 190 行内联公式 + 三份手写列表」改成「注册表 + 纯函数 + 统一评估」：
公式可单测、集合可审计、评估能区分「样本太少」与「真的有效」。
**口径未变**——所有窗口、单位、缺失默认值都与重构前逐位一致；
变化的是**可验证性**，不是回测结果。

---

## 一、模块职责（改因子只动这几处）

| 路径 | 职责 | 不许做什么 |
|:--|:--|:--|
| `quant/factors/spec.py` | 43 个因子的元数据、`FEATURES_*` 顺序、分组、一致性审计 | 不计算、不读文件 |
| `quant/factors/price.py` | 个股量价纯函数（MA/动量/波动/RSI/布林/量比） | 不做 I/O、不判断数据是否新鲜 |
| `quant/factors/context.py` | 市场宽度、行业中位数、行业 5 日动量 | 不用未来数据 |
| `quant/factors/altdata.py` | 技术指标/财务质量/分析师/筹码/两融/预告/估值面板 | 只读缓存；缺失整列 NaN |
| `quant/factors/evaluate.py` | IC / ICIR / NW-t / 分位价差 / 覆盖度 / BH-FDR | 不训练模型、不生成信号 |
| `scripts/excess_model.py` | 加载面板 → 调上述模块 → 拼行 → 训练/回测 | 不再内联因子公式 |
| `scripts/factor_ic.py` | 因子体检 CLI，输出 `artifacts/factor_ic.json` | 不判断「能否上线」 |
| `scripts/factor_ablation.py` | 分组消融，标签维度由 `len()` 生成 | 不再手写维度数字 |

## 二、数据流

```
data/backtest/cache/*.pkl        行情 / 涨停 / 资金流 / PE / 财务 PIT
        │
        ├─ load_panel()          取交易日、行情、涨停、题材、历史 OHLC、指数、regime
        ▼
_build_rows()                    每个信号日 × 每只候选 → 一行特征 + T+3 标签
        │                        （可选 horizons 生成 excess_2/3/5/10 多周期标签）
        │                        ├─ price.py   个股量价
        │                        └─ context.py 市场/行业聚合
        ▼
FEATURES_*（spec.py 定义列顺序）
        │
        ├─ excess_model.py       三折 purged walk-forward，Ridge/LGBM 对比
        ├─ factor_ablation.py    分组消融
        └─ factor_ic.py          因子体检（不训练）
```

## 三、因子契约

1. **列顺序即契约**：`FEATURES_*` 是元组，顺序就是训练矩阵列序。
   新增因子只能**追加**，不能插队或重排；否则已保存模型的 `bundle["features"]`
   与推理输入错位，且不会报错。
2. **必须注册**：任何进入 `FEATURES_*` 的名字必须在 `spec.py` 有 `FactorSpec`，
   否则 `ensure_consistent()` 抛错、训练入口拒绝启动。
3. **必须归组**：`FACTOR_GROUPS` 由注册表推导，`FEATURES_V2` 中未归组的因子会让
   `audit()` 返回 issue。历史缺陷：`net_inflow_5d` 进了 V2 却漏组，消融把 37 维标成 36。
4. **缺失策略显式**：`missing="nan"` 表示保留 NaN 交给 imputer；`missing="zero"`
   表示代码填 0。后者与真实 0 不可区分，属已知缺陷，必须在元数据里写明。
5. **PIT 边界**：财务因子按 `ann_date` 取最近一期；PE 分位用**扩张窗口**；
   行业归属取 `pit_stock_meta`。不使用当日收盘后才发布的数据。

### 当前规模（`audit()` 实测）

| 集合 | 维度 | 用途 |
|:--|--:|:--|
| `FEATURES_PROD` | 13 | 生产 Ridge 现役特征 |
| `FEATURES_EXT` | 24 | +估值/资金流/财务/行业 |
| `FEATURES_V2` | **37** | +量价形态/PE 分位/行业动量/资金流持续性 |
| `FEATURES_SEL` | 17 | 三折 IC 稳定为正的精选集 |
| `FEATURES_FULL` | 19 | 旧版全量，仅复现历史结论 |
| `FEATURES_CANDIDATES` | 27 | 7 类候选数据，研究用，不进生产 |
| `FEATURES_RESEARCH` | 64 | 体检全集 = V2 37 + 候选 27 |
| `FEATURES_ALPHA` | 13 | 通过 IC + 组合层双闸门的增量（当前为空增量） |
| `FEATURES_WATCH` | 6 | 观察名单：IC 过但组合负/折不稳/FDR 略高 |

分组：base 13 / value 2 / flow 7 / fin 2 / ind 4 / price 9 = 37。

## 四、标签与验证口径（评估的前提）

| 项 | 口径 |
|:--|:--|
| 标签 | 个股 T+1 开盘 → T+3 开盘**复权**收益 − 上证同期收益 |
| 多周期标签 | 仅在 `horizons=` / `--decay` 时生成 `excess_<h>`：T+1 开盘 → T+h 开盘（h≥2；h=1 恒为 0，已拒绝） |
| 复权 | `open_to_open_tr` 用 `pre_close` 桥接公司行动，不用 raw open 相除 |
| 折 | 2025H1 / 2025H2 / 2026 三段，训练截止严格早于测试首日 |
| purge | 默认 3 日：训练信号的 T+3 标签不得落进测试期 |
| 撮合 | `short_horizon.simulate`，含最低 5 元佣金、印花税、过户费、0.15%/边滑点 |
| 排除 | ST/*ST、退市整理、上市不足 1 年（在候选池层过滤） |

**样本量警告**：单次回测数字不可信（随机 selector 20 个种子 σ≈13.8pp）。
任何因子结论至少要看三折方向一致性，不能只看累计收益。

## 五、有效性指标怎么读

| 指标 | 定义 | 读法 |
|:--|:--|:--|
| 覆盖度 | 非空因子值 / 有标签样本 | < 50% 时 IC 再高也不稳；先补数据 |
| IC | 逐日横截面 Spearman 秩相关，日度等权 | 全样本 \|IC\| ≥ 0.03 才算有信号 |
| ICIR | IC 均值 / IC 标准差 | 衡量方向稳定性；> 0.3 较稳 |
| NW-t | Newey-West HAC（lag=5） | T+3 重叠标签下，普通 t 会虚高；\|t\| ≥ 2 才算显著 |
| FDR q | Benjamini-Hochberg | 一次体检 37 个因子，q < 0.1 才值得进入下一步 |
| Q5−Q1 | 最高分位 − 最低分位平均超额 | ≤ 0 说明高分位反而更差，不能用于 Top1 |
| 单调性 | 分位序号与组均值的 Spearman | 接近 +1 才是单调有效；U 型不算 |
| 横截面差异 | 同日取值是否至少两档 | 全为同一值 ⇒ `regime/breadth/idx_pct/lu_ratio` 这类**状态变量**，IC 无定义，只能做环境控制 |
| IC 衰减 | 同一因子在 T+2/3/5/10 开盘标签上的 IC 路径 | 半衰期 = \|IC\| 首次降到首周期一半的周期；越短越适合短持有 |

强度分档只是**统计描述**，不是交易建议：

- `显著`：\|IC\| ≥ 0.03 且 \|NW-t\| ≥ 2
- `边际`：\|IC\| ≥ 0.02 且 \|NW-t\| ≥ 1.5
- `不显著`：其余
- `无横截面差异`：同日所有股票取值相同（状态变量，不是缺数据）
- `无样本`：有效 IC 天数 = 0 且不是状态变量

## 六、新增一个因子：四步

以「5 日主力净流入占成交额」为例：

1. **注册**：在 `spec.py` 的 `_SPECS` 追加
   `FactorSpec("lg5_ratio", "flow", "flow", "nan", "5 日大单净流入 / 成交额")`；
2. **计算**：在 `_build_rows` 的 `if aux:` 分支算出该字段（纯公式尽量放 `price.py`）；
3. **引用**：把名字追加到 `FEATURES_V2`（只能追加）；若要参与消融，确认它已归组；
4. **验证**：
   ```bash
   E:/anaconda3/python.exe -m pytest tests/test_factors.py -q
   E:/anaconda3/python.exe scripts/factor_ic.py --top 40
   ```
   `audit()` 必须 `ok=True`；体检里覆盖度、NW-t、Q5−Q1 三项都要看。

## 七、验证状态（2026-11-12）

| 项 | 结果 |
|:--|:--|
| 单元测试 | `tests/test_factors.py` 21 项、`test_factor_eval.py` 15 项、`test_factor_pipeline.py` 7 项，全部通过 |
| 全量 pytest | 151 项通过 |
| `selftest.py` | 1182 项（新增 5 项源码锁），通过 |
| `smoke.py` | 31 项通过 |
| `gen_scripts_index.py --check` | 一致 |
| 真实数据体检（窗口验证） | `--start 20260601 --end 20261112`：79 信号日 / 853 候选；显著 3 / 边际 5 / 不显著 24 / 无横截面差异 5；FDR q<0.1 为 0 |
| IC 衰减（`--decay`） | 同一窗口 4 个周期跑通：`amt_ratio` 的 \|IC\| 0.165→0.129（T+2→T+10，慢衰减）、`lncirc` −0.072→−0.176→−0.111（先增强后回落）、`vol20` 半衰期 3 日 |
| 全量候选体检 | 2022-01-04~2026-11-11：1,111 信号日 / 11,220 候选 / 64 因子；27 个候选中 2 个过 IC 闸门（`profit_yoy`、`roe_yoy`） |
| 组合层增量 | `profit_yoy` 加入 base13：+54.11% → +22.51%（**−31.60pp**）；`+revenue` 为 +34.50%（−19.61pp）⇒ **0 个晋级** |
| 全量回测重跑 | **未做**（成本高）。本次只保证「公式等价 + 评估口径可复现」，不宣称收益变化 |

> 窗口验证的三只「显著」是 `turnover`（IC +0.086，Q5−Q1 +1.05%）、`lncirc`（−0.138，−1.36%）、
> `ind_rel`（+0.103，但 Q5−Q1 ≈ −0.02%）。**样本仅 79 日，不能据此下因子结论**；
> 它只证明整条链路能跑通、且能暴露「IC 显著但分位价差为负」这种矛盾。
> 5 个 `无横截面差异` 因子是 `idx_pct / regime_up / regime_down / breadth / lu_ratio` ——
> 同一天对所有股票取值相同，本就不该用横截面 IC 评价。

## 八、已知问题（不要当成已修）

1. `net_inflow_5d` 缺面板时填 0，与真实 0 不可区分；生产模型也是按 0 训练的，
   改动需重训并重跑回测；
2. `FEATURES_FULL` 的 6 个 legacy 因子（`mom3/ret5/close_pos/streak/rel_pct/gap`）
   已不进入扩展集，保留只为复现旧结论；
3. 题材成分股仍是当前快照（`ths_member` 无 in/out_date），题材类因子存在前视，
   绝对收益不可信，只能读相对排序；
4. IC 衰减已覆盖 T+2/3/5/10，但**未做 20 日以上长周期**；且各周期标签互相重叠，
   半衰期只是描述性指标，不能当独立样本的显著性检验；
5. 候选数据里 `forecast_pct` 在候选池覆盖 0%、分析师 46~60%、筹码/两融 36~66%，
   低覆盖因子的 IC 只代表「有数据的那一小撮」；
6. 因子体检是统计描述，不包含交易成本、容量与冲击成本；
7. 5 个市场状态因子（`idx_pct` / `regime_up` / `regime_down` / `breadth` / `lu_ratio`）
   同日对所有股票取值相同，**不能**用横截面 IC 排名判断去留；它们的作用是环境控制。

## 九、复现命令

```bash
# 1) 因子契约与公式单测（秒级）
E:/anaconda3/python.exe -m pytest tests/test_factors.py tests/test_factor_eval.py tests/test_factor_pipeline.py -q

# 2) 因子体检（需行情/资金流/PE/财务面板；输出 artifacts/factor_ic.json）
E:/anaconda3/python.exe scripts/factor_ic.py --top 40 --q 5 --min-coverage 0.5
#    加 --decay 看 IC 衰减（T+2/3/5/10），加载更慢
E:/anaconda3/python.exe scripts/factor_ic.py --start 20260601 --end 20261112 --decay

# 3) 分组消融（重；输出 artifacts/factor_ablation.json）
E:/anaconda3/python.exe scripts/factor_ablation.py

# 4) 训练并保存生产模型
E:/anaconda3/python.exe scripts/excess_model.py --feature-set prod --save-model data/models/excess_ridge_prod.joblib
```

---

风险提示：以上内容仅供研究参考，不构成投资建议。市场有风险，投资需谨慎，历史表现不预示未来收益。
