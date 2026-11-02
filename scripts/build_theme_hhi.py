#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成「题材 → 成分股行业集中度(HHI)」缓存，供排除闸门使用。

HHI = Σ(该行业成分数 / 题材总成分数)²
  · 高（≥0.25）= 真产业题材（如华为鲲鹏 0.479，软件服务占 67%）
  · 低（<0.10） = 大杂烩（如参股银行 0.022，67 个行业各占几个）

⚠️ **前视声明**：行业映射用 `bak_basic` 的**当期快照**、成分用**当期** `ths_member`
   ⇒ 该 HHI 是「今天的题材结构」回灌全期回测，属**静态属性**（行业极少变更，风险低但非 PIT）。
   实盘用当期值是正确口径；回测里的作用是"排除结构上就不该做的题材"，不是预测。
"""
from __future__ import annotations

import pickle
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import datahub.rate_limit as rl  # noqa: E402
import scripts.backtest_portfolio as PF  # noqa: E402

CACHE = ROOT / "data" / "backtest" / "cache"


def main() -> int:
    pro = rl.get_pro()
    bb = pro.bak_basic(trade_date=__import__("datetime").date.today().strftime("%Y%m%d"))
    if bb is None or not len(bb):
        # 当日无数据时回退到最近可用交易日
        cal = pro.trade_cal(exchange="SSE", end_date="20261031")
        for d in sorted(cal[cal["is_open"] == 1]["cal_date"], reverse=True):
            bb = pro.bak_basic(trade_date=str(d))
            if bb is not None and len(bb):
                print(f"[hhi] bak_basic 回退到 {d}", file=sys.stderr)
                break
    ind = {str(r["ts_code"]): str(r["industry"] or "未分类") for _, r in bb.iterrows()}
    th = PF.load_themes_cached(pro, 40)

    out = {}
    for name, mem in th.items():
        cnt: dict[str, int] = {}
        for c in mem:
            k = ind.get(c) or "未分类"
            cnt[k] = cnt.get(k, 0) + 1
        tot = sum(cnt.values())
        if tot < 10:
            continue
        hhi = sum((v / tot) ** 2 for v in cnt.values())
        top = max(cnt, key=cnt.get)
        out[name] = {"hhi": round(hhi, 4), "n": tot,
                     "top_industry": top,
                     "top_share": round(cnt[top] / tot, 4),
                     "n_industries": len(cnt)}
    p = CACHE / "theme_hhi.pkl"
    with p.open("wb") as fh:
        pickle.dump(out, fh)
    lo = sorted(out.items(), key=lambda kv: kv[1]["hhi"])[:5]
    hi = sorted(out.items(), key=lambda kv: -kv[1]["hhi"])[:5]
    print(f"[hhi] → {p}（{len(out)} 个题材）", file=sys.stderr)
    print("  最低 5 个：" + "、".join(f"{k}({v['hhi']:.3f})" for k, v in lo), file=sys.stderr)
    print("  最高 5 个：" + "、".join(f"{k}({v['hhi']:.3f})" for k, v in hi), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
