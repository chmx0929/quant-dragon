# -*- coding: utf-8 -*-
"""在**现有策略的推荐名单内**做排序研究：哪些特征能识别「推荐后 1–5 天就会拉升」的票。

与之前几次研究的区别（关键）
  · 之前：在全体域样本上找形态/因子 ⇒ 样本大但噪音多，且与"最终推荐"无关。
  · 本次：样本 = **策略实际产出的推荐**（plan 里的每题材选中票），只问一件事——
    「同一批推荐里，谁先涨」。

标签（用户口径：1–5 天内拉升）
  MFE5 = max(high[T+1..T+5]) / open[T+1] − 1   ← **5 日内最大浮盈**（冲高回落也能被捕捉）
  对照标签：RET5 = close[T+5]/open[T+1] − 1（5 日末收益），以及 hit8（5 日内是否触及 +8%）

特征（信号日 T 可知，全部来自现有数据）
  vr(量比) / pct(涨幅) / distMA20 / circ(流通市值) / amt(成交额) /
  vol20(20日波动) / pos60(60日位置) / bias20 / p85(cost85_dev) / conc(筹码带宽) /
  m20(融资余额20日变化) / mratio(融资余额占流通市值)

统计
  对每个特征算 Spearman rank IC（特征 vs 标签），分 IS(<20250701) / OOS(≥)；
  另给出按特征三分位的 MFE5 均值差（Top1/3 − Bottom1/3）。
"""
from __future__ import annotations

import glob
import pickle
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

MKT = ROOT / "data" / "backtest" / "cache" / "marketx_20240102_20261027.pkl"
CHIPS = ROOT / "data" / "backtest" / "cache" / "alt_chips_20240102_20261009.pkl"
MARGIN = ROOT / "data" / "margin" / "margin.pkl"
PLAN = sorted((ROOT / "data" / "backtest" / "cache").glob("plan_g_6.0_12.0_pt1_d680_selsmall_s3.pkl"))
SPLIT = "20250701"


def rank_ic(x, y):
    """Spearman IC（无 scipy 时用秩相关手算）。"""
    if len(x) < 30:
        return None
    rx = np.argsort(np.argsort(x)).astype(float)
    ry = np.argsort(np.argsort(y)).astype(float)
    rx -= rx.mean()
    ry -= ry.mean()
    d = (rx * rx).sum() ** 0.5 * (ry * ry).sum() ** 0.5
    return float((rx * ry).sum() / d) if d > 0 else None


def main() -> int:
    if not PLAN:
        print("缺 plan 缓存（先跑一次 --selector small --geom 6.0:12.0:120）", file=sys.stderr)
        return 2
    _raw = pickle.loads(PLAN[-1].read_bytes())
    plan = _raw.get("plan") if isinstance(_raw, dict) and "plan" in _raw else _raw
    mkt = pickle.load(open(MKT, "rb"))
    chips = pickle.load(open(CHIPS, "rb"))["rows"]
    margin = pickle.load(open(MARGIN, "rb"))
    days = sorted(mkt)
    di = {d: i for i, d in enumerate(days)}

    rows = []
    for key, orders in plan.items():
        # plan 的键可能是日期字符串（历史版本是下标）——两种都兼容
        if isinstance(key, str):
            if not (len(key) == 8 and key.isdigit()):
                continue                      # 跳过 'sig' 等元数据键
            k = di[key]
        else:
            k = int(key)
        if k + 5 >= len(days):
            continue
        d = days[k]
        nxt, d5 = days[k + 1], days[k + 5]
        ch = chips.get(d) or {}
        m_t = margin.get(d) or {}
        m_20 = margin.get(days[max(0, k - 20)]) or {}
        for od in orders:
            c = od.get("code")
            if not c:
                continue
            b0 = (mkt.get(nxt) or {}).get(c)
            if not b0 or not b0.get("open"):
                continue
            ent = float(b0["open"])
            highs, closes = [], []
            ok = True
            for j in range(1, 6):
                b = (mkt.get(days[k + j]) or {}).get(c)
                if not b:
                    ok = False
                    break
                highs.append(float(b.get("high") or 0))
                closes.append(float(b.get("close") or 0))
            if not ok or not closes:
                continue
            mfe = max(highs) / ent - 1
            ret5 = closes[-1] / ent - 1
            # 信号日特征
            b = (mkt.get(d) or {}).get(c) or {}
            closes_h = []
            for j in range(max(0, k - 60), k + 1):
                bb = (mkt.get(days[j]) or {}).get(c)
                if bb and bb.get("close"):
                    closes_h.append(float(bb["close"]))
            if len(closes_h) < 25:
                continue
            cl = np.array(closes_h)
            ma20 = cl[-20:].mean()
            rets = np.diff(np.log(cl[-21:]))
            vol20 = float(rets.std() * np.sqrt(252)) if len(rets) >= 20 else np.nan
            hi60 = max(float((mkt.get(days[j]) or {}).get(c, {}).get("high") or 0)
                       for j in range(max(0, k - 59), k + 1))
            lo60 = min(float((mkt.get(days[j]) or {}).get(c, {}).get("low") or 1e9)
                       for j in range(max(0, k - 59), k + 1))
            amts = [float((mkt.get(days[j]) or {}).get(c, {}).get("amount") or 0)
                    for j in range(max(0, k - 5), k)]
            amt5 = np.mean(amts) if amts else 0
            cc = ch.get(c)
            rows.append({
                "date": d, "code": c,
                "mfe5": mfe, "ret5": ret5, "hit8": 1.0 if mfe >= 0.08 else 0.0,
                "vr": (float(b.get("amount") or 0) / amt5) if amt5 > 0 else np.nan,
                "pct": float(b.get("pct_chg") or 0),
                "distMA20": (cl[-1] / ma20 - 1) * 100 if ma20 else np.nan,
                "circ": float(b.get("circ_mv") or 0) / 1e4,
                "amt": float(b.get("amount") or 0) / 1e5,
                "vol20": vol20,
                "pos60": ((cl[-1] - lo60) / (hi60 - lo60)) if hi60 > lo60 else np.nan,
                "bias20": (cl[-1] / ma20 - 1) * 100 if ma20 else np.nan,
                "p85": cc[1] if cc else np.nan,
                "conc": (cc[1] - cc[0]) if cc else np.nan,
                "m20": (float(m_t[c]) / float(m_20[c]) - 1) if (c in m_t and c in m_20 and m_20[c]) else np.nan,
                "mratio": (float(m_t[c]) / (float(b.get("circ_mv") or 0) * 1e4)
                           if (c in m_t and b.get("circ_mv")) else np.nan),
            })

    print(f"推荐样本（plan 每题材选中票）: {len(rows)} 条")
    iso = [r for r in rows if r["date"] < SPLIT]
    oos = [r for r in rows if r["date"] >= SPLIT]
    print(f"  IS {len(iso)} / OOS {len(oos)}")
    for lbl, rs in (("IS", iso), ("OOS", oos)):
        mfe = np.array([r["mfe5"] for r in rs])
        hit = np.mean([r["hit8"] for r in rs]) * 100
        print(f"  {lbl}: MFE5 均 {mfe.mean()*100:+.2f}%  中位 {np.median(mfe)*100:+.2f}%  "
              f"5日内触及+8% 比例 {hit:.1f}%")

    feats = ["vr", "pct", "distMA20", "circ", "amt", "vol20", "pos60", "bias20",
             "p85", "conc", "m20", "mratio"]
    print(f"\n{'特征':10s}{'IS_IC(MFE)':>12s}{'IS_IC(RET)':>12s}{'OOS_IC(MFE)':>13s}"
          f"{'OOS_IC(RET)':>13s}{'判定':>6s}")
    print("-" * 68)
    out = []
    for f in feats:
        res = {}
        for lbl, rs in (("is", iso), ("oos", oos)):
            v = np.array([r[f] if (r[f] == r[f]) else np.nan for r in rs])
            m = np.isfinite(v)
            if m.sum() < 30:
                res[lbl] = (None, None)
                continue
            res[lbl] = (rank_ic(v[m], np.array([r["mfe5"] for r in rs])[m]),
                        rank_ic(v[m], np.array([r["ret5"] for r in rs])[m]))
        a = res["is"][0]
        b = res["oos"][0]
        mark = "★" if (a is not None and b is not None and abs(a) >= 0.08
                       and abs(b) >= 0.08 and a * b > 0) else ""
        out.append((f, res, mark))
        print(f"{f:10s}{(a if a is not None else 0):>12.3f}"
              f"{(res['is'][1] or 0):>12.3f}{(b if b is not None else 0):>13.3f}"
              f"{(res['oos'][1] or 0):>13.3f}{mark:>6s}")
    passed = [f for f, _r, mk in out if mk]
    print(f"\n双向一致的排序特征：{passed if passed else '无'}")

    # 对通过的特征，看三分位的 MFE5 差
    for f in passed:
        print(f"\n=== {f} 三分位（MFE5）===")
        for lbl, rs in (("IS", iso), ("OOS", oos)):
            v = np.array([r[f] if r[f] == r[f] else np.nan for r in rs])
            y = np.array([r["mfe5"] for r in rs])
            m = np.isfinite(v)
            if m.sum() < 30:
                continue
            q1, q2 = np.quantile(v[m], [1/3, 2/3])
            lo = y[m][v[m] <= q1]
            hi = y[m][v[m] > q2]
            print(f"  {lbl}: 低1/3 {lo.mean()*100:+.2f}%(n={len(lo)})  "
                  f"高1/3 {hi.mean()*100:+.2f}%(n={len(hi)})  Δ {(hi.mean()-lo.mean())*100:+.2f}pp")
    return 0


if __name__ == "__main__":
    sys.exit(main())
