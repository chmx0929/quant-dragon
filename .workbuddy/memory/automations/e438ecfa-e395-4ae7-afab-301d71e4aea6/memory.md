# 自动化：H01 尾盘回马枪 纸面信号扫描（live）

## 固定口径
- 执行：`E:/anaconda3/python.exe scripts/huimaqiang_scan.py --mode live`
- 产物路径**以 stderr 打印的 `产物 → <path>` 为准**，不按文件名猜。
- 汇报三层：候选池概览（still_alive / likely_out）→ 逐条状态（含「大概率出局」必须明示）→ signals（无则写「今日无回马枪信号」+ rejected 的 reason）。
- 尾部必须原样附风险声明。
- 参数只读不写：stop 5% / target 8% / max_hold 10 / entry 14:50 / VOL_SHRINK_RATIO=1/3 / LOW_BREAK_TOL=0.985 / 回调 D+2~D+5。
- 退出码：8=缓存过期（先跑 refresh_market_daily.py + backfill_limit_list.py）；2 或 skipped 非空=非交易日/非盘中，合法跳过。

## 执行历史
- 2026-12-10 15:02（首次）退出码 0。缓存 marketx/limit 均 20261209。候选 4 条（4 只），still_alive=1 / likely_out=3。
  **signals = 0**，4 条全部因「未缩量」被否（H01 硬门槛：当日累计成交额 > 涨停日成交额×1/3 即出局）。
  最接近的一条 002407.SZ 也只到门槛 1.16 倍。产物 `reports/hmq_live_20261210.json`。
  教训/注意：15:02 执行已过 14:50 入场时点，即便出信号也只是纸面记录，不可当作可成交价。
- 2026-12-11 14:55 退出码 0。缓存 marketx/limit 均 20261210（新鲜）。候选 2 条 / 2 只，
  still_alive=2 / likely_out=0。**signals = 0**，两条全部因「未缩量」被否：
  603370.SH（D+2）额 318540 vs 门槛 62981 千元 = 5.06 倍；000889.SZ（D+3）394920 vs 167971 = 2.35 倍。
  两只昨收均远在涨停日底线之上，卡点纯在量能。产物 `reports/hmq_live_20261211.json`。
  若连续多日全部卡「未缩量」，可考虑加一列输出「实际倍数」，便于看清差多远（不改参数）。
