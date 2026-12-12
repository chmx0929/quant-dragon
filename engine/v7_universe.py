"""v7 上市资格与交易日生效名称。证券主表包含上市、暂停和退市股票。"""
from __future__ import annotations

import pickle
from math import isfinite
from datetime import datetime
from pathlib import Path

from config import v7 as V7
from datahub.pickle_io import write_pickle

CACHE = Path(__file__).resolve().parents[1] / "data/alt/v7_security_master.pkl"


def daily_scores(path):
    """收盘与回测只读日频得分，单日损坏不应清空整段历史。"""
    try:
        with path.open("rb") as fh:
            raw = pickle.load(fh)
    except (OSError, EOFError, pickle.UnpicklingError):
        return {}
    scores = {}
    for day, value in raw.items():
        try:
            score = float(value)
        except (TypeError, ValueError):
            continue
        if 0 <= score <= 100:
            scores[str(day)] = int(score)
    return scores


def entry_blocks(score, count, *, sent_min, min_limit_up, sent_max=101):
    """返回情绪、涨停家数两道门各自是否拦截。启用的门缺数据时不得开新仓。"""
    missing_score = score is None or not isfinite(score)
    blocked = (sent_min > 0 or sent_max < 100) if missing_score else not sent_min <= score <= sent_max
    return blocked, min_limit_up > 0 and (count is None or not isfinite(count) or count < min_limit_up)


def _snapshot(pro, through):
    fields = "ts_code,market,list_date,delist_date"
    stocks = {}
    for status in ("L", "D", "P"):
        frame = pro.stock_basic(exchange="", list_status=status, fields=fields)
        if frame is None or (status != "P" and frame.empty):
            raise RuntimeError(f"证券主表 {status} 数据未就绪")
        for row in frame.fillna("").itertuples():
            stocks[row.ts_code] = (row.market, row.list_date, row.delist_date)
    names = {}
    offset = 0
    while True:
        page = pro.namechange(offset=offset, limit=5000, fields="ts_code,name,start_date,end_date")
        if page is None:
            raise RuntimeError("历史名称接口未返回数据")
        for row in page.fillna("").itertuples():
            names.setdefault(row.ts_code, []).append((row.start_date, row.end_date, row.name))
        offset += len(page)
        if len(page) < 5000:
            break
    if not names:
        raise RuntimeError("证券历史名称缺失")
    for intervals in names.values():
        intervals.sort(reverse=True)
    return {"through": through, "stocks": stocks, "names": names}


def load_master(as_of):
    """在使用日期超出覆盖时刷新完整主表，失败时拒绝按过期名称出信号。"""
    today = datetime.now().strftime("%Y%m%d")
    if as_of > today:
        raise ValueError(f"不能读取未来日期的证券资格 {as_of}")
    if CACHE.is_file():
        with CACHE.open("rb") as fh:
            master = pickle.load(fh)
        if master["through"] >= as_of:
            return master
    from datahub.rate_limit import get_pro
    master = _snapshot(get_pro(), today)
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    write_pickle(CACHE, master)
    return master


def stock_name(master, code, day):
    for start, end, name in master["names"].get(code, ()):
        if start <= day and (not end or day <= end):
            return name
    return ""


def eligible(master, code, day, prefixes=V7.EXCLUDE_PREFIX, exclude_st=True):
    security = master["stocks"].get(code)
    if not security or V7.is_excluded_code(code, prefixes):
        return False
    board, listed, delisted = security
    if not listed or day < listed or (delisted and day >= delisted):
        return False
    if prefixes == V7.EXCLUDE_PREFIX and board != "主板":
        return False
    if not exclude_st:
        return True
    name = stock_name(master, code, day)
    return bool(name) and "ST" not in name.upper() and "退" not in name
