#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""拉取同花顺全量标签成分（1579 个有区分度的指数），供回测 universe 使用。

为什么需要
----------
现有 `portfolio_themes_40.pkl` 只有 40 个题材；而 `ths_index` 里有
**1579 个有区分度的标签**（成分 10~150 只），覆盖 概念(N) / 行业(I) / 地域(R) / 主题(TH)。
用户洞察（2026-10-22）：一只股票天然属于多个标签（1 行业 + 1 地域 + N 概念），
舆情命中的粒度不确定（合肥出政策 → 地域；半导体涨价 → 行业/概念），
所以 universe 应该有**多粒度标签的并集**，而不是 40 个窄题材。

前视说明
--------
`ths_member` 只有当前快照（无 in_date/out_date），所以本 universe **含前视**。
用户判断「主流业务切换不大，前视不算大问题」——本脚本按该前提提供全量标签；
需要去前视对比时用 `--universe industry / multidim`。

输出
----
`data/backtest/cache/ths_full_<n>.pkl`：{标签名: set(主板股票)}，格式与
`load_themes_cached` 完全一致，可直接被 `backtest_plan_portfolio.py` 消费。
"""
import os
import pickle
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import datahub.rate_limit as rl  # noqa: E402
from scripts.backtest_portfolio import MAIN_BOARD_PREFIX, CACHE_DIR  # noqa: E402

MIN_CNT, MAX_CNT = 10, 150


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    pro = rl.get_pro()
    tx = pro.ths_index()
    good = tx[(tx["count"] >= MIN_CNT) & (tx["count"] <= MAX_CNT)]
    print(f"[harvest] 目标 {len(good)} 个标签（成分 {MIN_CNT}~{MAX_CNT}）", flush=True)

    out, fail = {}, []
    t0 = time.time()
    for i, r in enumerate(good.itertuples(), 1):
        code, name = r.ts_code, r.name
        try:
            mem = pro.ths_member(ts_code=code)
            s = {c for c in mem["con_code"].tolist()
                 if c and c.split(".")[0][:3] in MAIN_BOARD_PREFIX}
            if len(s) >= 10:
                out[name] = s
        except Exception as e:  # noqa: BLE001
            fail.append((code, name, str(e)[:40]))
        if i % 100 == 0:
            el = time.time() - t0
            eta = el / i * (len(good) - i)
            print(f"  {i}/{len(good)}  已收 {len(out)} 个  失败 {len(fail)}  "
                  f"耗时 {el/60:.1f}min  ETA {eta/60:.1f}min", flush=True)
        time.sleep(0.05)

    path = os.path.join(CACHE_DIR, f"ths_full_{len(out)}.pkl")
    with open(path, "wb") as f:
        pickle.dump(out, f)
    print(f"\n[harvest] 完成：{len(out)} 个标签 / {sum(len(v) for v in out.values())} 条成分记录")
    print(f"[harvest] → {path}")
    if fail:
        print(f"[harvest] 失败 {len(fail)} 个（前 5）：{fail[:5]}")
    # 标签密度：一只股票平均属于几个标签
    from collections import Counter
    cnt = Counter()
    for s in out.values():
        for c in s:
            cnt[c] += 1
    if cnt:
        vals = list(cnt.values())
        print(f"[harvest] 每只股票平均属于 {sum(vals)/len(vals):.1f} 个标签"
              f"（中位 {sorted(vals)[len(vals)//2]}，最多 {max(vals)}）")


if __name__ == "__main__":
    main()
