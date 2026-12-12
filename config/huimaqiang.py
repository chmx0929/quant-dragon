# -*- coding: utf-8 -*-
"""H01 独立纸面研究。配置不注册调度，也不管理 P01 账户。
实时扫描与历史回放共用首板和快照规则。成交限制、持有期和费用仅用于组合回测。
"""

STRATEGY_ID = "H01-HUIMAQIANG-v1"
FIRST_TIME_MAX = "103000"  # 首封时间上限 HHMMSS
OPEN_TIMES_MAX = 0  # 全天开板次数上限
TURNOVER_MIN = 5.0  # 首板换手率下限 %
TURNOVER_MAX = 15.0  # 首板换手率上限 %
SECTOR_LIMIT_MIN = 3  # 板块当日涨停家数下限
PULLBACK_MIN_DAYS = 2  # 回调最少交易日
PULLBACK_MAX_DAYS = 5  # 回调最多交易日
VOL_SHRINK_RATIO = 1 / 3  # 信号时累计成交额 / 首板日全天成交额
LOW_BREAK_TOL = 0.985  # 允许最低价虚破 1.5%
UPPER_HALF = 0.5  # 快照价位于首板低点至收盘区间的上半部
START_TIME = "14:46"  # 实时扫描窗口起点，预期调度另见 config.v7.SCHEDULE
ENTRY_TIME = "14:50"  # 观察分钟，历史模拟用下一分钟开盘价
MAX_ENTRY_PREMIUM = 0.01  # 模拟限价相对信号价最多上浮 1%
STOP_PCT = 5.0  # 止损 %
TARGET_PCT = 8.0  # 止盈 %
MAX_HOLD_DAYS = 10  # 买入日计 0，到期开始尝试卖出，受限会递延
MAX_POSITIONS = 1  # 组合回测只支持 1 仓，扫描器不检查占仓
INITIAL_CAPITAL = 100000.0  # 每笔估费的固定名义金额（元），不按净值调整
NOTE = "研究/纸面账户；未接入 P01；已模拟跳空与交易成本，仍需前向观察"
