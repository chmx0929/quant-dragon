# H01 尾盘回马枪

[策略与验证](../../docs/STRATEGY_HUIMAQIANG_V1.md) · [纸面扫描 SOP](../../docs/STRATEGY_HUIMAQIANG_LIVE_SOP.md)

- [参数](../../config/huimaqiang.py) 与 [统一扫描器](../../scripts/huimaqiang_scan.py) 负责主板非 ST 资格、首板筛选及 14:50 快照。
- [单仓回测](huimaqiang_portfolio.py) 从原始分钟回放直接生成信号，输出成交明细、两项优化对照和时间切分。运行 `E:/anaconda3/python.exe research/huimaqiang/huimaqiang_portfolio.py`，默认写入 `reports/hmq_execution.json`。
- [温和缩量试验](VOLUME_BAND_20261212.md)将成交额比限定为大于 1/3 且不超过 2/3。111 笔净胜率 39.64%，累计净收益 −46.81%，两段均亏损，不采用。独立[复跑脚本](volume_band.py)只写研究结果。
- 旧版收盘预筛事件、14:50 二次复核和同日卖出变体已停用。2026-12-12 复核后全期单仓 13 笔，胜率 23.08%，净收益 −37.85%。仅作独立纸面研究。
