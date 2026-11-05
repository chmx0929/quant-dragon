# -*- coding: utf-8 -*-
"""LLM 驱动的因子挖掘：由模型（LLM）提出公式，程序严格检验。

工作方式
  LLM 根据「已知有效方向」（反转、低换手、筹码、资金流、龙虎榜）提出**可机械计算**的公式，
  本脚本对每条公式算：截面 rank IC（逐日均值）、IS/OOS 一致性、高低分组价差。
  通过的公式再进入模型特征集 —— 形成「LLM 提案 → 严格检验 → 入库/淘汰」的闭环。

标签：y = open[T+1+H]/open[T+1] − 1（H=20，与 v4 同口径）
域：主板∩非ST∩题材成分 ∩ 成交额≥2亿 ∩ 流通≥30亿
"""
from __future__ import annotations

import pickle
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from quant.screen.domain import Domain   # noqa: E402

MKT = ROOT / "data" / "backtest" / "cache" / "marketx_20240102_20261027.pkl"
CHIPS = ROOT / "data" / "backtest" / "cache" / "alt_chips_20240102_20261009.pkl"
MARGIN = ROOT / "data" / "margin" / "margin.pkl"
SPLIT, H = "20250701", 20


def build():
    mkt = pickle.load(open(MKT, "rb"))
    chips = pickle.load(open(CHIPS, "rb"))["rows"]
    margin = pickle.load(open(MARGIN, "rb"))
    flow = {}
    fs = sorted((ROOT / "data" / "alt").glob("flow_*.pkl")) if (ROOT / "data" / "alt").exists() else []
    if fs:
        try:
            flow = pickle.loads(fs[-1].read_bytes())
        except Exception:  # noqa: BLE001
            flow = {}
    days = sorted(mkt)
    dom = Domain.load(days)
    mret = {d: float(np.median([float(b.get("pct_chg") or 0)
                                for b in (mkt.get(d) or {}).values()] or [0.0])) for d in days}
    ser: dict[str, list] = {}
    for i, d in enumerate(days):
        for c, b in (mkt.get(d) or {}).items():
            ser.setdefault(c, []).append((i, b))

    byday: dict[str, list] = {}
    for c, rs in ser.items():
        n = len(rs)
        if n < 45:
            continue
        idx = np.array([r[0] for r in rs])
        o = np.array([float(r[1].get("open") or 0) for r in rs])
        h = np.array([float(r[1].get("high") or 0) for r in rs])
        lo = np.array([float(r[1].get("low") or 0) for r in rs])
        cl = np.array([float(r[1].get("close") or 0) for r in rs])
        amt = np.array([float(r[1].get("amount") or 0) for r in rs])
        pct = np.array([float(r[1].get("pct_chg") or 0) for r in rs])
        circ = np.array([float(r[1].get("circ_mv") or 0) for r in rs])
        tor = np.array([float(r[1].get("turnover_rate") or 0) for r in rs])
        for k in range(30, n - 1 - H):
            d = days[int(idx[k])]
            if not dom.in_domain(c, d):
                continue
            if not (amt[k] / 1e5 >= 2 and circ[k] / 1e4 >= 30):
                continue
            k1, k2 = int(idx[k]) + 1, int(idx[k]) + 1 + H
            if k2 >= len(days) or idx[k + 1] != idx[k] + 1:
                continue
            b1 = (mkt.get(days[k1]) or {}).get(c)
            b2 = (mkt.get(days[k2]) or {}).get(c)
            if not b1 or not b2 or not b1.get("open") or not b2.get("open"):
                continue
            y = float(b2["open"]) / float(b1["open"]) - 1
            ma20 = cl[max(0, k - 19):k + 1].mean()
            amt20 = amt[max(0, k - 19):k + 1].mean()
            amt5 = amt[max(0, k - 4):k + 1].mean()
            hi20, lo20 = h[max(0, k - 19):k + 1].max(), lo[max(0, k - 19):k + 1].min()
            rng20 = (h[max(0, k - 19):k + 1] - lo[max(0, k - 19):k + 1]) / np.maximum(cl[max(0, k - 19):k + 1], 1e-9)
            rng5 = (h[max(0, k - 4):k + 1] - lo[max(0, k - 4):k + 1]) / np.maximum(cl[max(0, k - 4):k + 1], 1e-9)
            ch = (chips.get(d) or {}).get(c)
            fv = flow.get(d) or {}
            mt, m20 = (margin.get(d) or {}).get(c), (margin.get(days[max(0, int(idx[k]) - 20)]) or {}).get(c)
            # ---- LLM 提案的 12 条公式 ----
            vp_corr = float(np.corrcoef(cl[max(0, k - 9):k + 1],
                                        amt[max(0, k - 9):k + 1])[0, 1]) if k >= 10 else np.nan
            # ★ 修正：原写法误用当日字典 fv 去索引历史日 ⇒ 三个资金因子恒为 0（IC 恰为 0.000）。
            mf5 = sum((((flow.get(x) or {}).get(c) or {}).get("lg") or 0)
                      for x in days[max(0, int(idx[k]) - 4):int(idx[k]) + 1])
            sm5 = sum((((flow.get(x) or {}).get(c) or {}).get("sm") or 0)
                      for x in days[max(0, int(idx[k]) - 4):int(idx[k]) + 1])
            lhb_recent = 0.0
            for back in range(0, 20):
                j = int(idx[k]) - back
                if j < 0:
                    break
                _v = (flow.get(days[j]) or {}).get(c) or {}
                if "lhb" in _v:
                    lhb_recent = 1.0 / (back + 1)
                    break
            vals = {
                "vp_corr10": vp_corr,
                "close_pos": (cl[k] - lo[k]) / (h[k] - lo[k]) if h[k] > lo[k] else 0.5,
                "vol_expand5": float(sum(1 for j in range(max(0, k - 4), k + 1) if amt[j] > amt20 * 1.5)),
                "pullback_vol": ((cl[k] / ma20 - 1) * (amt5 / amt20)) if ma20 > 0 and amt20 > 0 else np.nan,
                "range_squeeze": float(rng5.mean() / rng20.mean()) if rng20.mean() > 0 else np.nan,
                "mf5_intensity": mf5,
                "sm5_rev": -sm5,
                "lhb_recent": lhb_recent,
                "chip_pos": ((cl[k] - float(ch[0])) / (float(ch[1]) - float(ch[0])))
                             if ch and float(ch[1]) > float(ch[0]) else np.nan,
                "margin_accel": (float(mt) / float(m20) - 1) if (mt and m20) else np.nan,
                "rs_rev5": -(cl[k] / cl[k - 5] - 1) if cl[k - 5] else np.nan,
                "turn_spike": (tor[k] / tor[max(0, k - 19):k + 1].mean())
                               if tor[max(0, k - 19):k + 1].mean() > 0 else np.nan,
                "pos20": (cl[k] - lo20) / (hi20 - lo20) if hi20 > lo20 else np.nan,
            }
            byday.setdefault(d, []).append((vals, y))
    return byday


def main() -> int:
    byday = build()
    names = list(next(iter(byday.values()))[0][0].keys())
    print(f"样本 {sum(len(v) for v in byday.values()):,} · 因子 {len(names)} 条（LLM 提案）\n")
    print(f"{'因子':16s}{'IS_IC':>8s}{'OOS_IC':>8s}{'IS价差':>9s}{'OOS价差':>9s}  判定")
    print("-" * 62)
    passed = []
    for nm in names:
        res = {}
        for w, cond in (("is", lambda d: d < SPLIT), ("oos", lambda d: d >= SPLIT)):
            ics, spreads = [], []
            for d, arr in byday.items():
                if not cond(d):
                    continue
                v = np.array([a[0][nm] if a[0][nm] == a[0][nm] else np.nan for a in arr])
                y = np.array([a[1] for a in arr])
                m = np.isfinite(v)
                if m.sum() < 40:
                    continue
                vv, yy = v[m], y[m]
                rv = np.argsort(np.argsort(vv)).astype(float)
                ry = np.argsort(np.argsort(yy)).astype(float)
                rv -= rv.mean()
                ry -= ry.mean()
                den = (rv * rv).sum() ** 0.5 * (ry * ry).sum() ** 0.5
                if den > 0:
                    ics.append(float((rv * ry).sum() / den))
                k1 = max(1, len(vv) // 3)
                order = np.argsort(-vv)
                spreads.append(float(yy[order[:k1]].mean() - yy[order[-k1:]].mean()))
            res[w] = (float(np.mean(ics)) if ics else 0.0,
                      float(np.mean(spreads)) * 100 if spreads else 0.0)
        mark = ""
        if res["is"][0] * res["oos"][0] > 0 and abs(res["oos"][0]) >= 0.02:
            mark = "★通过"
            passed.append(nm)
        print(f"{nm:16s}{res['is'][0]:>8.3f}{res['oos'][0]:>8.3f}"
              f"{res['is'][1]:>+8.2f}%{res['oos'][1]:>+8.2f}%  {mark}")
    print(f"\n通过（双向同号且 |OOS IC|≥0.02）：{passed if passed else '无'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
