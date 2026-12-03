#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""细分行业 ETF 层：为每个行业挑选「成交额最大的 ETF」，拉日线。

挑选：ETF 名称含行业关键词 → 取近 40 日平均成交额最大者。
输出：data/etf/industry_etf.pkl {industry: {code,name,avg_amt,dates,close,pct,amount}}
"""
from __future__ import annotations
import pickle, sys, time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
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


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    from scripts.backtest_ab_tx import _pro
    pro = _pro()
    fb = pro.fund_basic(market="E")
    names = [(str(r["ts_code"]), str(r["name"]), str(r.get("list_date") or "")) for _, r in fb.iterrows()]
    BAD = ("港股", "港", "恒生", "纳斯达克", "标普", "美国", "日经", "德国", "法国", "非银", "科创板", "科创",
           "QDII", "韩", "中韩", "日", "东南亚", "增强", "主动", "联接", "LOF",
           "期货", "债", "货币", "商品")
    result = {}
    for ind, kws in MAP.items():
        cands = []
        for code, nm, ld in names:
            if "ETF" not in nm and "LOF" not in nm:
                continue
            if any(b in nm for b in BAD):
                continue
            if ld and ld > "20231231":
                continue
            if any(k in nm for k in kws):
                cands.append((code, nm, ld))
        if not cands:
            print(f"  {ind}: 无匹配 ETF", flush=True)
            continue
        # 近 40 日成交额最大的候选
        best = None
        for code, nm, ld in cands[:12]:
            try:
                _end = datetime.now().strftime("%Y%m%d")
                df = pro.fund_daily(ts_code=code, start_date="20260901", end_date=_end)
                time.sleep(0.06)
            except Exception:  # noqa: BLE001
                continue
            if df is None or len(df) < 20:
                continue
            avg = float(df["amount"].astype(float).mean())
            if best is None or avg > best[0]:
                best = (avg, code, nm)
        if best is None:
            print(f"  {ind}: 候选无成交数据", flush=True)
            continue
        avg, code, nm = best
        try:
            _end = datetime.now().strftime("%Y%m%d")
            df = pro.fund_daily(ts_code=code, start_date="20220104", end_date=_end)
            time.sleep(0.06)
        except Exception:  # noqa: BLE001
            continue
        if df is None or len(df) < 100:
            continue
        df = df.sort_values("trade_date")
        result[ind] = {"code": code, "name": nm, "avg_amt": avg,
                       "dates": [str(x) for x in df["trade_date"]],
                       "close": [float(x) for x in df["close"]],
                       "pct": [float(x) for x in df["pct_chg"]],
                       "amount": [float(x or 0) for x in df["amount"]]}
        print(f"  {ind} → {nm}（{code}，近40日均额 {avg/1e4:.0f} 万）", flush=True)
    (OUT / "industry_etf.pkl").write_bytes(pickle.dumps(result))
    print(f"[done] {len(result)} 个行业 ETF", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
