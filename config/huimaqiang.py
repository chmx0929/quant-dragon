# -*- coding: utf-8 -*-
"""H01 尾盘回马枪（独立研究策略；不并入 P01 / RULE_PROFILE）。"""
STRATEGY_ID = "H01-HUIMAQIANG-v1"
FIRST_TIME_MAX = "103000"   # 首封时间上限 HHMMSS
OPEN_TIMES_MAX = 0          # 全天开板次数上限
TURNOVER_MIN = 5.0         # 首板换手率下限 %
TURNOVER_MAX = 15.0        # 首板换手率上限 %
SECTOR_LIMIT_MIN = 3       # 板块当日涨停家数下限
PULLBACK_MIN_DAYS = 2      # 回调最少交易日
PULLBACK_MAX_DAYS = 5      # 回调最多交易日
VOL_SHRINK_RATIO = 1/3     # 回调日成交量 / 涨停日成交量
LOW_BREAK_TOL = 0.985      # 允许最低价虚破 1.5%
UPPER_HALF = 0.5           # 收盘需在涨停实体上半部
ENTRY_TIME = "14:50"       # 尾盘入场时间
STOP_PCT = 5.0             # 止损 %
TARGET_PCT = 8.0           # 止盈 %
MAX_HOLD_DAYS = 10         # 最长持有交易日
MAX_POSITIONS = 1          # 单仓独立账户
INITIAL_CAPITAL = 100000.0
NOTE = "研究/纸面账户；未接入 P01；需前向观察与滑点/跳空压力测试"
