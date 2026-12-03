# 量化看盘“刷新全部数据”改造（2026-11-16）

## 改造前

按钮只运行：

    scripts/export_quantbox_all.py

它只重建快照：

- rank/concepts/indices
- 低吸/追涨/打板/舆情/大佬方案
- regime/组合/health

本地系统只是重新读取最新一份 engine.pick 产物，不重新选股。
首板概率也不在 export_all 里。

## 改造后

按钮行为：

    [刷新全部数据]
      → scripts/quantbox_refresh.py
        1. daily_panorama.py
           - 涨停梯队 + 成分快照
           - engine.pick 选股
           - 当日舆情抓取/增量刷新
           - 计划书 / Tushare 27 接口 / 报告
        2. export_quantbox_all.py
           - 低吸/追涨/打板/舆情/大佬/本地系统
        3. export_quantbox_first_limit.py
           - 首板概率
        4. export_quantbox_health.py
           - 健康检查

## 异步

daily_panorama 可能跑几分钟，不能塞进原来的 180 秒接口。

新流程：

- POST /api/quantbox/quant/schemes/refresh 立即返回 202
- 后台 detached 运行 quantbox_refresh.py
- 前端每 3 秒轮询
  GET /api/quantbox/quant/schemes/refresh-status
- 完成后自动重载全部快照

状态文件：

    data/plugin/quantbox_refresh_status.json

锁：

    data/plugin/quantbox_refresh.lock

防止重复点击启动多个 engine.pick。

## 当前结果（测试）

用 --skip-panorama --skip-first 验证编排：

- export_quantbox_all 20.2 秒
- 数据日 20261116
- 目标日 20261117
- local_system 1 只
- 低吸 10 / 追涨 10 / 打板 15 / 舆情 15
- health: first_limit、strategy_health 仍 stale（测试故意跳过）
- 完整刷新会补 first_limit

## 说明

- 舆情不是单独脚本：engine.pick 内部 ensure_today_news 会抓取/增量刷新
- 本地系统不再只读旧产物，而是先跑 daily_panorama/engine.pick
- 首板概率也纳入刷新
- 失败不会静默：status.state=failed，前端显示失败步骤
- 只影响看盘快照，不改 QuantBox 交易逻辑

## 部署

改动包含：

- scripts/quantbox_refresh.py
- dsh-plugin-v2/lib/index.js 路由
- vendor/dsh-leekbox/src/client/quant-tab.js 前端
- dsh-plugin-v2/lib/client.js 构建产物

需要重启 DSH 才能加载新的 host 路由和 client bundle。
