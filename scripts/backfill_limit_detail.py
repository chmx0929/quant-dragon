#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""补全涨停明细历史（20240102 起）：`limit_list_d` 全字段逐日落地。

为什么要补
----------
现有 `limits_*.pkl` 只存了「每日涨停股代码集合」（`{date: set}`），
而 `limit_list_d` 实际有 18 个字段（`limit_times` 连板数、`up_stat`、`first_time` 首封时间、
`open_times` 炸板次数、`fd_amount` 封单额、`limit` U/D/Z 状态……）——
这些正是「梯队结构」（连板高度分布 / 龙头 / 封板质量）的原料，此前被丢掉了。

产物
----
`data/backtest/cache/limit_detail_{start}_{end}.pkl`
    dict[trade_date] -> list[dict]（保留全部 18 字段）

口径与边界（必须一起读）
------------------------
· **题材标签补不了**：`ths_member` 只有当前成分（无日期参数），用今天的成分去套历史涨停 = 前视偏差。
  因此本文件只做「行业级」（`limit_list_d.industry`），**不做题材级梯队**。
  现有 `data/limit_up/ladder_*.json` 里的题材分组仍只有最近 12 天，属不可补范围。
· `limit` 字段：U=涨停 / D=跌停 / Z=炸板；`limit_times` 为连板数（首板=1）。
· 涨停名单官方口径**不含 ST**，与 `engine.pick` 的推算一致。
"""
import os
import pickle
import sys
import time
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import datahub.rate_limit as rl  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE = os.path.join(ROOT, "data", "backtest", "cache")
MARKET = os.path.join(CACHE, "marketx_20240102_20261009.pkl")
OUT = os.path.join(CACHE, "limit_detail_20240102_20261021.pkl")


def trading_days():
    """交易日取自 marketx 的键（与回测底座严格同源），再补上之后的日期。"""
    with open(MARKET, "rb") as f:
        days = list(pickle.load(f).keys())
    days = [d for d in days if d >= "20240102"]
    # marketx 只到 20261009；之后用交易日历补齐
    try:
        pro = rl.get_pro()
        cal = pro.trade_cal(exchange="SSE", start_date=days[-1], end_date="20261021")
        extra = [r["cal_date"] for _, r in cal.iterrows()
                 if str(r["is_open"]) == "1" and r["cal_date"] > days[-1]]
        days += extra
    except Exception as e:  # noqa: BLE001
        print(f"[warn] 交易日历补齐失败：{e}", file=sys.stderr)
    return sorted(set(days))


def main():
    pro = rl.get_pro()
    days = trading_days()
    print(f"[limit_detail] 目标 {len(days)} 个交易日：{days[0]} ~ {days[-1]}", flush=True)

    # 断点续跑：已有文件里的日期跳过
    got = {}
    if os.path.exists(OUT):
        try:
            with open(OUT, "rb") as f:
                got = pickle.load(f)
            print(f"[limit_detail] 已有 {len(got)} 天，续跑", flush=True)
        except Exception:
            got = {}

    t0 = time.time()
    fail, empty = [], []
    for i, d in enumerate(days, 1):
        if d in got and got[d]:
            continue
        try:
            df = pro.limit_list_d(trade_date=d)
            if df is None or len(df) == 0:
                got[d] = []
                empty.append(d)
            else:
                got[d] = df.to_dict(orient="records")
        except Exception as e:  # noqa: BLE001
            fail.append((d, str(e)[:80]))
            continue
        if i % 50 == 0:
            print(f"  {i}/{len(days)}  {d}  累计 {sum(len(v) for v in got.values())} 行  "
                  f"{time.time() - t0:.0f}s", flush=True)

    # 字段清洗：NaN -> None（避免 pickle 里带 float('nan') 影响下游比较）
    cleaned = {}
    for d, rows in got.items():
        out_rows = []
        for r in rows:
            out_rows.append({k: (None if (isinstance(v, float) and v != v) else v)
                             for k, v in r.items()})
        cleaned[d] = out_rows

    with open(OUT, "wb") as f:
        pickle.dump(cleaned, f)

    n_rows = sum(len(v) for v in cleaned.values())
    n_days = len([d for d, v in cleaned.items() if v])
    print(f"\n[limit_detail] 完成：{n_days} 天有数据 / {len(cleaned)} 天，"
          f"共 {n_rows} 行，耗时 {time.time() - t0:.0f}s", flush=True)
    print(f"[limit_detail] 空日 {len(empty)} 个，失败 {len(fail)} 个", flush=True)
    if fail[:5]:
        print(f"  失败样本：{fail[:5]}", flush=True)

    # 校验：与既有 limits_*.pkl 的涨停集合比对（同日 U 名单重叠率）
    lp = os.path.join(CACHE, "limits_20240102_20261009.pkl")
    if os.path.exists(lp):
        with open(lp, "rb") as f:
            limits = pickle.load(f)
        inter = union = 0
        for d in list(limits)[:200]:
            a = set(limits.get(d) or set())
            b = {r["ts_code"] for r in cleaned.get(d, []) if r.get("limit") == "U"}
            inter += len(a & b)
            union += len(a | b) if (a or b) else 0
        print(f"[校验] 与 limits pkl 的 U 名单 Jaccard = {inter/union:.3f}（样本 200 天）"
              if union else "[校验] 无重叠样本", flush=True)
    print(f"[limit_detail] → {OUT}", flush=True)


if __name__ == "__main__":
    main()
