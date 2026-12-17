"""长停牌前的最后成交基准。只供盯市收益使用，不补写停牌日价格或成交额。"""

from __future__ import annotations

import math
import numpy as np

from config import a21337 as cfg
from . import provider as src


def required(cal, raw, master):
    """锁定建图前一天仍无估值、但已在窗口开始前上市的股票。"""
    days = cal["sessions"][-cfg.HISTORY_DAYS :]
    src.check(
        len(days) == cfg.HISTORY_DAYS and list(raw) == days, "停牌锚点行情日期不完整"
    )
    codes = master.index
    seen = np.zeros(len(codes), bool)
    for d in days[:-41]:
        z = raw[d]
        seen |= codes.isin(z.index[z.close.notna()])
    listed = master.list_date.lt(days[0]).to_numpy()
    ongoing = (master.delist_date.eq("") | master.delist_date.gt(days[-42])).to_numpy()
    return sorted(codes[~seen & listed & ongoing].tolist())


def validate(expected, records, first_day, master):
    """每只缺失估值的股票必须恰好一条，且日期早于本次报价窗口。"""
    src.check(
        isinstance(records, dict) and sorted(records) == sorted(expected),
        "停牌基准股票清单不完整",
    )
    for code, x in records.items():
        d = x["last_trade"]
        src.date(d)
        src.check(
            master.at[code, "list_date"] <= d < first_day
            and x["code"] == code
            and x["before"] == first_day,
            "长停牌前价错日或证券不符 " + code,
        )
        close, factor = float(x["close"]), float(x["adj_factor"])
        src.check(
            math.isfinite(close * factor) and close > 0 and factor > 0,
            "长停牌前价或复权因子有误 " + code,
        )


def collect(pro, cal, raw, master):
    """只向前取更早的真实交易日。无法找到原始行情时暂停本次计算。"""
    first = next(iter(raw))
    symbols = required(cal, raw, master)
    output = {}
    for code in symbols:
        end = src.add(first, -1)
        data = src.query(
            pro,
            "daily",
            "ts_code,trade_date,close",
            ts_code=code,
            start_date=master.at[code, "list_date"],
            end_date=end,
            limit=1,
        )
        src.check(
            len(data) == 1
            and data.ts_code.eq(code).all()
            and data.trade_date.iloc[0] <= end,
            "无法确认停牌前最后交易日 " + code,
        )
        last = data.trade_date.iloc[0]
        factor = src.query(
            pro,
            "adj_factor",
            "ts_code,trade_date,adj_factor",
            ts_code=code,
            trade_date=last,
        )
        src.check(
            len(factor) == 1
            and factor.trade_date.eq(last).all()
            and factor.ts_code.eq(code).all(),
            "停牌基准的复权因子错日 " + code,
        )
        output[code] = dict(
            code=code,
            before=first,
            last_trade=last,
            close=float(data.close.iloc[0]),
            adj_factor=float(factor.adj_factor.iloc[0]),
        )
    validate(symbols, output, first, master)
    return output
