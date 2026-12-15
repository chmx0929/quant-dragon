# 387个同花顺概念：近250交易日区间走势折线图

> 数据截至2026-12-11；窗口为最近251个交易日（当日+此前250交易日，i-250..i）；只读研究，不改P01。
> 图 PDF：distillation/analysis/all_concepts_250/all_concepts_250d_trend.pdf（387页，按区间位置从高到低）。
> 逐概念索引：distillation/analysis/all_concepts_250/TREND_250D_README.md；单图目录：distillation/analysis/all_concepts_250/charts/。

## 一、图怎么画

- 指数：同群弹性票高波动篮子（最多20只，按全区间波动率筛选；剔除当前ST/退市）；2022-12-30=100；
- 窗口：最近251个交易日（i-250..i）；与区间位置表的250日窗口完全一致；
- 图中红线=同群弹性票等权指数；粉带=250日高低区间；红/绿虚线=250日高/低；蓝点=当前；
- 标题标注细概念和区间位置；右上角标注高/低/当前/篮子波动；页脚标注THS成员→同群相关→同群弹性→篮子，以及代表最多/最少弹性票；
- 387个有效概念各一张；科创次新股无同群相关样本，未画。

## 二、示例

- 华为昇腾：chart 886058_TI.png；区间位置46.72%；高点2026-05-19、低点2026-11-25；
- 机器人概念：chart 885517_TI.png；区间位置37.00%；
- DeepSeek概念：chart 886100_TI.png；区间位置33.98%；
- PEEK材料：chart 886063_TI.png；区间位置12.63%；
- 芬太尼：chart 885805_TI.png；区间位置87.90%（最高）；
- 石墨电极：chart 885781_TI.png；区间位置5.37%（最低）。

## 三、读数

- 387个有效概念，区间位置中位数22.44%；高于50%的13个，高于30%的108个；
- 高位：芬太尼87.90%、血氧仪78.87%、ST板块68.71%、摘帽65.59%、乳业61.62%；
- 低位：石墨电极5.37%、可燃冰7.02%、赛马概念8.10%、盐湖提锂8.47%、AI手机8.72%；
- 多数概念在2026-05/06见250日高点，2026-11见低点；当前大多处于高点回落后的低位区；
- 单图右上角可看每只概念的250日高/低绝对值和日期；页脚可直接看代表最多/最少弹性票。

## 四、链接

- 图 PDF：https://github.com/chmx0929/quant-dragon/blob/master/distillation/analysis/all_concepts_250/all_concepts_250d_trend.pdf
- 387图索引：https://github.com/chmx0929/quant-dragon/blob/master/distillation/analysis/all_concepts_250/TREND_250D_README.md
- 华为昇腾示例：https://github.com/chmx0929/quant-dragon/blob/master/distillation/analysis/all_concepts_250/charts/886058_TI.png
- 机器人示例：https://github.com/chmx0929/quant-dragon/blob/master/distillation/analysis/all_concepts_250/charts/885517_TI.png
- 芬太尼（最高）示例：https://github.com/chmx0929/quant-dragon/blob/master/distillation/analysis/all_concepts_250/charts/885805_TI.png
- 区间位置与弹性票表：https://github.com/chmx0929/quant-dragon/blob/master/research/p01/ALL_CONCEPTS_250.md
- 本地：[ALL_CONCEPTS_250D_CHARTS.md](<E:/quant-dragon/research/p01/ALL_CONCEPTS_250D_CHARTS.md>)

## 五、口径提醒

- 窗口为251个交易日（当日+此前250交易日），与区间位置一致；如严格取250个点（不含首日），高/低点可能略有差异；
- 指数只取同群弹性票高波动篮子；同群相关过滤/代表票规则与ALL_CONCEPTS_250.md一致；
- 篮子按全区间波动率事后筛选；已按当前简称剔除ST/退市，属于事后剔除；
- 250日窗口是统一参考；线上250日用于板块低点，卖点回撤高点是买入以来；
- 仅研究，不构成推荐；P01未改。

> 仅为量化研究参考，不构成投资建议。
