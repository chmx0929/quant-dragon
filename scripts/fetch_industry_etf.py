#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""刷新冻结的行业 ETF 映射及其基金前复权日线。

显式研究重选按选择日可得的最近 40 条成交额排序。
输出：data/etf/industry_etf.pkl {industry: {code,name,avg_amt,dates,close,pct,amount}}
"""
from __future__ import annotations
import argparse
import pickle
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from datahub.fund_prices import adjust_fund_prices
from datahub.pickle_io import write_pickle

OUT = ROOT / "data" / "etf"

# 行业 → ETF 名称关键词（按覆盖股票数排序的前 40 个行业）
MAP = {
    "电气设备": ["电力设备", "新能源"], "元器件": ["电子"], "专用机械": ["机械", "高端装备"],
    "软件服务": ["软件"], "汽车配件": ["汽车"], "化工原料": ["化工"],
    "半导体": ["半导体"], "医疗保健": ["医疗"], "化学制药": ["医药"], "机械基件": ["机械"],
    "通信设备": ["通信"], "建筑工程": ["基建", "建筑"], "环境保护": ["环保"],
    "电器仪表": ["电力设备", "装备"], "家用电器": ["家电"], "食品": ["食品"],
    "塑料": ["化工"], "生物制药": ["生物医药", "医药"], "互联网": ["互联网", "计算机"],
    "IT设备": ["计算机"], "家居用品": ["家居", "家电"], "小金属": ["有色"],
    "中成药": ["中药", "医药"], "服饰": ["纺织", "服装"], "农药化肥": ["农业", "化工"],
    "广告包装": ["传媒"], "航空": ["军工", "航空"], "文教休闲": ["消费", "传媒"],
    "证券": ["证券"], "仓储物流": ["物流", "交通运输"], "纺织": ["纺织"],
    "供气供热": ["公用事业"], "区域地产": ["地产"], "银行": ["银行"],
    "农业综合": ["农业"], "工程机械": ["机械"], "染料涂料": ["化工"],
    "医药商业": ["医药"], "矿物制品": ["建材"], "黄金": ["黄金"],
    "煤炭开采": ["煤炭"], "白酒": ["白酒", "酒"], "保险": ["保险"],
    "全国地产": ["地产"], "石油开采": ["石油"], "火力发电": ["电力"],
    "水力发电": ["电力"], "新型电力": ["电力"], "水运": ["交通运输"],
    "钢铁": ["钢铁"], "出版业": ["传媒"], "影视音像": ["传媒"], "旅游服务": ["旅游"],
}


def select_mapping(pro, as_of):
    basic = pd.concat([pro.fund_basic(market="E", status=status) for status in ("L", "D")])
    exclude = ("港", "恒生", "纳斯达克", "标普", "美国", "日经", "德国", "法国", "非银", "科创",
               "QDII", "韩", "日", "东南亚", "增强", "主动", "联接", "LOF", "期货", "债", "货币", "商品")
    funds = {}
    for r in basic.itertuples():
        name, listed = str(r.name), str(r.list_date)
        retired = str(getattr(r, "delist_date", ""))
        if (listed.isdigit() and listed <= as_of and (not retired.isdigit() or retired > as_of)
                and "ETF" in name and not any(w in name for w in exclude)):
            funds[str(r.ts_code)] = name
    amounts, result = {}, {}
    for sector, keywords in MAP.items():
        ranked = []
        for code, name in sorted(funds.items()):
            if not any(k in name for k in keywords):
                continue
            if code not in amounts:
                df = pro.fund_daily(ts_code=code, end_date=as_of, limit=40)
                recent = df[df.trade_date <= as_of].sort_values("trade_date").tail(40) if len(df) else df
                amounts[code] = (float(recent.amount.mean()) if len(recent) == 40
                                 and not recent.amount.isna().any() else None)
            if amounts[code] is not None:
                ranked.append((-amounts[code], code, name))
        if ranked:
            amount, code, name = min(ranked)
            result[sector] = {"code": code, "name": name, "avg_amt": -amount,
                              "mapping_selected_on": as_of}
    if not result:
        raise ValueError("没有满足 40 条已公布日线的行业基金")
    return result


def fund_history(pro, code, start, end):
    """按四年取数，保持每次返回小于接口单次行数上限。"""
    chunks, factors = [], []
    begin = pd.Timestamp(start)
    while begin <= pd.Timestamp(end):
        last = min(begin + pd.DateOffset(years=4) - pd.Timedelta(days=1), pd.Timestamp(end))
        kw = dict(ts_code=code, start_date=begin.strftime("%Y%m%d"), end_date=last.strftime("%Y%m%d"))
        chunks.append(pro.fund_daily(**kw))
        factors.append(pro.fund_adj(**kw))
        begin = last + pd.Timedelta(days=1)
    raw = pd.concat(chunks).set_index("trade_date").sort_index()
    factor = pd.concat(factors).set_index("trade_date").sort_index()["adj_factor"].astype(float)
    if raw[["amount", "pct_chg"]].isna().any().any():
        raise ValueError(f"{code} 成交额或官方涨跌幅缺失")
    priced = adjust_fund_prices(raw, factor)
    quote = {field: priced[field].astype(float).tolist() for field in ("open", "high", "low", "close", "amount")}
    quote.update(dates=priced.index.astype(str).tolist(), pct=priced["pct_chg"].astype(float).tolist(),
                 adj_factor=factor.reindex(priced.index).tolist(), price_basis="fund_adj_qfq")
    return quote, raw


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--mapping", type=Path, default=OUT / "industry_etf.pkl")
    ap.add_argument("--out", type=Path, default=OUT / "industry_etf.pkl")
    ap.add_argument("--end", default=datetime.now().strftime("%Y%m%d"))
    ap.add_argument("--reselect", metavar="YYYYMMDD", help="研究用途：按该日期重选代理并写独立输出")
    ap.add_argument("--verify-raw", action="store_true", help="要求每个原始日收盘、涨跌幅和成交额与未复权输入一致")
    a = ap.parse_args()
    from datahub.rate_limit import get_pro
    pro = get_pro()
    if a.reselect:
        if a.out.resolve() == (OUT / "industry_etf.pkl").resolve() or a.reselect > a.end:
            ap.error("重选需写独立输出且选择日不晚于行情截止日")
        mapping = select_mapping(pro, a.reselect)
    else:
        mapping = pickle.loads(a.mapping.read_bytes())
    histories, result = {}, {}
    for name, info in mapping.items():
        code = info["code"]
        if code not in histories:
            histories[code] = fund_history(pro, code, "20220104", a.end)
        quote, raw = histories[code]
        if a.verify_raw:
            if info["dates"] != quote["dates"]:
                raise ValueError(f"{code} 历史报价日期与冻结原表不一致")
            for old_key, field in (("close", "close"), ("amount", "amount"), ("pct", "pct_chg")):
                if not np.allclose(raw[field], info[old_key], rtol=0, atol=1e-7):
                    raise ValueError(f"{code} {field} 与冻结原表不一致")
        if info.get("dates") and not a.verify_raw and a.out.resolve() == a.mapping.resolve():
            if not set(info["dates"]).issubset(quote["dates"]):
                raise ValueError(f"{code} 更新结果缺少原缓存交易日")
        result[name] = {k: info[k] for k in ("code", "name", "avg_amt", "mapping_selected_on") if k in info}
        result[name].update(quote)
    if not result:
        raise ValueError("缺少行业ETF映射")
    a.out.parent.mkdir(parents=True, exist_ok=True)
    write_pickle(a.out, result)
    print(f"{len(result)} 行业，{len(histories)} 只基金；{a.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
