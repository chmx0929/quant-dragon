# 个股概念/板块/行业联动（2026-11-17）

## 功能

个股详情弹窗新增：

- 所属行业
- 所属 THS 板块
- 所属概念
- 每个板块/概念显示涨跌幅和成分数量
- 点击板块/概念，展开成分股表
- 成分股显示：代码/名称/现价/涨幅/成交额/换手
- 点击成分股，打开该股详情

## 数据链路

    Tushare ths_index + ths_member
    + stock_basic 行业
    + quantbox_rank 最新行情
    → data/plugin/quantbox_taxonomy.json

- 818 个板块（708 THS + 110 行业）
- 5,602 只股票
- 18.4 MB
- 成员缓存：data/plugin/quantbox_ths_members_cache.json

## API

- GET /api/quantbox/taxonomy/stock?code=000001.SZ
- GET /api/quantbox/taxonomy/board?key=ths:884112.TI

## 前端

- vendor/dsh-leekbox/src/client/detail.js：所属分类 + 成分股表
- panel.js：把 onOpenStock 传给详情窗
- core.js：新增两个 API 常量

## 刷新

build_stock_taxonomy.py 已加入 export_quantbox_all.py。  
首次构建会拉 702 个 THS 板块成员；之后走缓存，刷新只更新行情/行业聚合。

## 限制

- THS 概念覆盖不等于全市场所有概念
- stock_basic 行业是当前快照，不是历史 PIT
- 成分股行情来自 quantbox_rank 最新快照，盘中不是逐笔实时
- 需要重启 DSH 加载新 host 路由和 client bundle
