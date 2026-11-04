# -*- coding: utf-8 -*-
"""波动率分组：推荐后 1–5 天内「拉升」概率。

背景：`rank_mfe_study.py` 发现 `vol20`（20 日年化波动）是唯一双向一致的排序特征
（IC vs MFE5：IS +0.176 / OOS +0.149）。本脚本量化它对"1–5 天内拉升"的影响，
并给出**代价**（同一批票的 5 日末收益、最大回撤方向）。

输出：按 vol20 三分位的 MFE5 / 触及 +5% / 触及 +8% / RET5，IS 与 OOS 分别统计。
"""
from __future__ import annotations

import glob
import pickle
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
MKT = ROOT / "data" / "backtest" / "cache" / "marketx_20240102_20261027.pkl"
PLAN_GLOB = "plan_g_6.0_12.0_pt1_d680_selsmall_s3.pkl"
SPLIT = "20250701"


def main() -> int:
    fs = sorted(glob.glob(str(ROOT / "data" / "backtest" / "cache" / PLAN_GLOB)))
    if not fs:
        print("缺 plan 缓存", file=sys.stderr)
        return 2
    raw = pickle.loads(open(fs[-1], "rb").read())
    plan = raw.get("plan") if isinstance(raw, dict) and "plan" in raw else raw
    mkt = pickle.load(open(MKT, "rb"))
    days = sorted(mkt)
    di = {d: i for i, d in enumerate(days)}

    rows = []
    for key, orders in plan.items():
        if isinstance(key, str):
            if not (len(key) == 8 and key.isdigit()):
                continue
            k = di.get(key)
            d_sig = key
        else:
            k = int(key)
            d_sig = days[k] if 0 <= k < len(days) else None
        if k is None or d_sig is None or k + 5 >= len(days):
            continue
        nxt = days[k + 1]
        for od in orders:
            c = od.get("code")
            if not c:
                continue
            b0 = (mkt.get(nxt) or {}).get(c)
            if not b0 or not b0.get("open"):
                continue
            ent = float(b0["open"])
            hs, cs, ok = [], [], True
            for j in range(1, 6):
                b = (mkt.get(days[k + j]) or {}).get(c)
                if not b:
                    ok = False
                    break
                hs.append(float(b.get("high") or 0))
                cs.append(float(b.get("close") or 0))
            if not ok or not cs:
                continue
            cl = [float((mkt.get(days[j]) or {}).get(c, {}).get("close") or 0)
                  for j in range(max(0, k - 60), k + 1)]
            cl = [x for x in cl if x > 0]
            if len(cl) < 25:
                continue
            r = np.diff(np.log(np.array(cl[-21:])))
            if len(r) < 20:
                continue
            rows.append((d_sig, float(r.std() * np.sqrt(252)),
                         max(hs) / ent - 1, cs[-1] / ent - 1))

    print(f"推荐样本 {len(rows)}")
    for lbl, sub in (("IS", [x for x in rows if x[0] < SPLIT]),
                     ("OOS", [x for x in rows if x[0] >= SPLIT])):
        v = np.array([x[1] for x in sub])
        mfe = np.array([x[2] for x in sub])
        ret = np.array([x[3] for x in sub])
        q1, q2 = np.quantile(v, [1 / 3, 2 / 3])
        print(f"\n{lbl}（n={len(sub)}）  三分位阈值 vol20 {q1:.2f} / {q2:.2f}")
        print(f"  {'分组':8s}{'n':>6s}{'MFE5均':>9s}{'触及+5%':>9s}{'触及+8%':>9s}"
              f"{'RET5均':>9s}{'胜率':>7s}")
        for nm, sel in (("低波动", v <= q1), ("中", (v > q1) & (v <= q2)), ("高波动", v > q2)):
            print(f"  {nm:8s}{sel.sum():>6d}{mfe[sel].mean()*100:>8.2f}%"
                  f"{(mfe[sel] >= 0.05).mean()*100:>8.1f}%{(mfe[sel] >= 0.08).mean()*100:>8.1f}%"
                  f"{ret[sel].mean()*100:>8.2f}%{(ret[sel] > 0).mean()*100:>6.1f}%")
    return 0


if __name__ == "__main__":
    sys.exit(main())
