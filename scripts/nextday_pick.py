# -*- coding: utf-8 -*-
"""次日收益选股：T 日收盘出信号 → T+1 开盘买入 → T+2 开盘卖出（T+1 制度约束）。

用户口径（2026-11-04）
  · 目标：**次日收益率最大化**，全仓买入、下一个交易日卖出
  · 不考虑仓位管理 / 持仓周期 / 止盈止损 —— 只看选股准不准
  · 故本脚本只回答两件事：① 哪些因子在 1 日尺度上有排序能力；② 按它选出的组合扣成本后是否为正

标签
  fwd1 = open[T+2] / open[T+1] − 1
  （A 股 T+1：T+1 买入当天不可卖，最早 T+2 卖出；用**开盘价**两端对齐，避免收盘价撮合不可得）

域
  真实选股域 = 主板(600/601/603/605/000/001/002/003) ∩ 非ST ∩ 题材成分（quant/screen/domain.py）
  另加流动性与可成交约束：成交额 ≥ 2 亿、流通市值 ≥ 30 亿、次日有开盘价

成本
  双边合计 0.20%（佣金万2.5×2=0.05% + 卖出印花税 0.05% + 滑点 0.05%×2=0.10%）
  ⇒ 组合收益同时给"毛"和"净"两版，净 = 毛 − 0.20%（每日换手一次）

用法
  python scripts/nextday_pick.py                 # IC 全表 + Top-N 组合
  python scripts/nextday_pick.py --topn 1 3 5 10
"""
from __future__ import annotations

import argparse
import pickle
import statistics
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from quant.screen.domain import Domain   # noqa: E402

MKT = ROOT / "data" / "backtest" / "cache" / "marketx_20240102_20261027.pkl"
CHIPS = ROOT / "data" / "backtest" / "cache" / "alt_chips_20240102_20261009.pkl"
MARGIN = ROOT / "data" / "margin" / "margin.pkl"
SPLIT = "20250701"
COST = 0.0020          # 双边 0.20%

FEATS = ["ret1", "ret5", "ret20", "vr", "tor", "vol20", "pos60", "amt", "circ",
         "c85", "conc", "m20", "mratio", "amp", "gap"]


def rank_ic(x, y):
    if len(x) < 50:
        return None
    rx = np.argsort(np.argsort(x)).astype(float)
    ry = np.argsort(np.argsort(y)).astype(float)
    rx -= rx.mean()
    ry -= ry.mean()
    d = (rx * rx).sum() ** 0.5 * (ry * ry).sum() ** 0.5
    return float((rx * ry).sum() / d) if d > 0 else None


def build():
    mkt = pickle.load(open(MKT, "rb"))
    chips = pickle.load(open(CHIPS, "rb"))["rows"]
    margin = pickle.load(open(MARGIN, "rb"))
    days = sorted(mkt)
    dom = Domain.load(days)
    di = {d: i for i, d in enumerate(days)}

    # code → 升序 (day_index, bar)
    ser: dict[str, list] = {}
    for i, d in enumerate(days):
        for c, b in (mkt.get(d) or {}).items():
            ser.setdefault(c, []).append((i, b))

    rows = []   # (date, code, feats.., fwd1)
    for c, rs in ser.items():
        if len(rs) < 25:
            continue
        idx = np.array([r[0] for r in rs])
        cl = np.array([float(r[1].get("close") or 0) for r in rs])
        op = np.array([float(r[1].get("open") or 0) for r in rs])
        hi = np.array([float(r[1].get("high") or 0) for r in rs])
        lo = np.array([float(r[1].get("low") or 0) for r in rs])
        amt = np.array([float(r[1].get("amount") or 0) for r in rs])
        pct = np.array([float(r[1].get("pct_chg") or 0) for r in rs])
        circ = np.array([float(r[1].get("circ_mv") or 0) for r in rs])
        tor = np.array([float(r[1].get("turnover_rate") or 0) for r in rs])
        n = len(rs)
        for k in range(21, n - 2):
            d = days[int(idx[k])]
            if not dom.in_domain(c, d):
                continue
            if not (amt[k] / 1e5 >= 2 and circ[k] / 1e4 >= 30):
                continue
            # T+1 开盘买、T+2 开盘卖：要求这两根 bar 都存在且连续
            if idx[k + 1] != idx[k] + 1 or idx[k + 2] != idx[k] + 2:
                continue
            o1 = (mkt.get(days[int(idx[k]) + 1]) or {}).get(c)
            o2 = (mkt.get(days[int(idx[k]) + 2]) or {}).get(c)
            if not o1 or not o2 or not o1.get("open") or not o2.get("open"):
                continue
            fwd1 = float(o2["open"]) / float(o1["open"]) - 1
            amt5 = amt[max(0, k - 4):k + 1].mean()
            r = np.diff(np.log(cl[max(0, k - 20):k + 1]))
            ch = (chips.get(d) or {}).get(c)
            mt, m20 = (margin.get(d) or {}).get(c), (margin.get(days[max(0, int(idx[k]) - 20)]) or {}).get(c)
            hi60 = float(hi[max(0, k - 59):k + 1].max())
            lo60 = float(lo[max(0, k - 59):k + 1].min())
            rows.append((
                d, c,
                pct[k] / 100.0,                                    # ret1
                (cl[k] / cl[k - 5] - 1) if cl[k - 5] else np.nan,   # ret5
                (cl[k] / cl[k - 20] - 1) if cl[k - 20] else np.nan,  # ret20
                (amt[k] / amt5) if amt5 > 0 else np.nan,           # vr
                tor[k],                                            # tor
                float(r.std() * np.sqrt(252)) if len(r) >= 20 else np.nan,  # vol20
                ((cl[k] - lo60) / (hi60 - lo60)) if hi60 > lo60 else np.nan,  # pos60
                amt[k] / 1e5,                                      # amt
                circ[k] / 1e4,                                     # circ
                float(ch[1]) if ch else np.nan,                     # c85
                (float(ch[1]) - float(ch[0])) if ch else np.nan,    # conc
                (float(mt) / float(m20) - 1) if (mt and m20) else np.nan,  # m20
                (float(mt) / (circ[k] * 1e4)) if (mt and circ[k]) else np.nan,  # mratio
                ((hi[k] - lo[k]) / cl[k]) if cl[k] else np.nan,     # amp
                ((op[k] / cl[k - 1] - 1)) if cl[k - 1] else np.nan,  # gap
                fwd1,
            ))
    return rows


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--topn", type=int, nargs="+", default=[1, 3, 5, 10])
    a = ap.parse_args()
    rows = build()
    print(f"域内样本 {len(rows):,}（主板∩非ST∩题材 ∩ 成交额≥2亿 ∩ 流通≥30亿）")
    is_r = [r for r in rows if r[0] < SPLIT]
    oos = [r for r in rows if r[0] >= SPLIT]
    for lbl, rs in (("IS", is_r), ("OOS", oos)):
        y = np.array([r[-1] for r in rs])
        print(f"  {lbl}: n={len(rs):,} 次日均收益 {y.mean()*100:+.4f}% 中位 {np.median(y)*100:+.4f}% "
              f"胜率 {(y>0).mean()*100:.1f}%")

    print(f"\n{'因子':8s}{'IS_IC':>8s}{'OOS_IC':>8s}  判定")
    print("-" * 34)
    names = ["ret1", "ret5", "ret20", "vr", "tor", "vol20", "pos60", "amt",
             "circ", "c85", "conc", "m20", "mratio", "amp", "gap"]
    best = None
    ics = {}
    for j, nm in enumerate(names):
        res = {}
        for lbl, rs in (("is", is_r), ("oos", oos)):
            v = np.array([r[2 + j] if r[2 + j] == r[2 + j] else np.nan for r in rs])
            y = np.array([r[-1] for r in rs])
            m = np.isfinite(v)
            res[lbl] = rank_ic(v[m], y[m]) if m.sum() >= 50 else None
        ics[nm] = res
        mark = ""
        if res["is"] and res["oos"] and abs(res["is"]) >= 0.02 and abs(res["oos"]) >= 0.02 \
                and res["is"] * res["oos"] > 0:
            mark = "★"
        print(f"{nm:8s}{(res['is'] or 0):>8.3f}{(res['oos'] or 0):>8.3f}  {mark}")

    # ---------- 多因子合成：只用在**两个窗口都同向**的因子，按 OOS IC 符号加权 ----------
    cons = [(nm, (1.0 if ics[nm]["oos"] > 0 else -1.0)) for nm in names
            if ics[nm]["is"] and ics[nm]["oos"] and ics[nm]["is"] * ics[nm]["oos"] > 0
            and abs(ics[nm]["oos"]) >= 0.02]
    if len(cons) >= 3:
        print(f"\n=== 多因子合成（{len(cons)} 个双向一致因子：{', '.join(n for n, _ in cons)}）===")
        # 每日截面 rank（避免量纲差异），再按方向求和
        bydayz: dict[str, list] = {}
        for r in rows:
            bydayz.setdefault(r[0], []).append(r)
        comp_days: dict[str, list] = {}
        for d, arr in bydayz.items():
            if len(arr) < 30:
                continue
            scores = np.zeros(len(arr))
            for nm, sg in cons:
                jj = names.index(nm)
                v = np.array([x[2 + jj] if x[2 + jj] == x[2 + jj] else np.nan for x in arr])
                m = np.isfinite(v)
                if m.sum() < 30:
                    continue
                rk = np.full(len(arr), np.nan)
                rk[m] = np.argsort(np.argsort(v[m])) / max(m.sum() - 1, 1)
                rk = np.where(np.isfinite(rk), rk - 0.5, 0.0)
                scores += sg * rk
            comp_days[d] = list(zip(scores, [x[-1] for x in arr]))
        for N in a.topn:
            for lbl, cond in (("IS", lambda d: d < SPLIT), ("OOS", lambda d: d >= SPLIT)):
                dayrets = []
                for d, arr in comp_days.items():
                    if not cond(d):
                        continue
                    arr = sorted(arr, key=lambda x: -x[0])
                    dayrets.append(sum(x[1] for x in arr[:N]) / N)
                if not dayrets:
                    continue
                gross = statistics.fmean(dayrets)
                eq = 1.0
                for x in dayrets:
                    eq *= (1 + x - COST)
                ann = (eq ** (252 / len(dayrets)) - 1) * 100
                print(f"  合成 N={N:<3d}{lbl}: {len(dayrets):4d}天 日均毛 {gross*100:+.4f}% "
                      f"净 {(gross-COST)*100:+.4f}% 日胜率 {sum(1 for x in dayrets if x>COST)/len(dayrets)*100:4.1f}% "
                      f"年化 {ann:+7.1f}%")

    # Top-N 组合（用 OOS 也一致的因子；若没有则用 IS 最强）
    pick = [nm for nm, r in ics.items()
            if r["is"] and r["oos"] and r["is"] * r["oos"] > 0 and abs(r["oos"]) >= 0.02]
    pick.sort(key=lambda nm: -abs(ics[nm]["oos"]))
    if not pick:
        print("\n无双向一致因子 ⇒ 不构建组合")
        return 0
    f = pick[0]
    j = names.index(f)
    sign = 1.0 if ics[f]["oos"] > 0 else -1.0
    print(f"\n用最强一致因子 {f}（OOS IC {ics[f]['oos']:+.3f}，方向 {'正' if sign>0 else '负'}）构建每日 Top-N")
    byday: dict[str, list] = {}
    for r in rows:
        v = r[2 + j]
        if v != v:
            continue
        byday.setdefault(r[0], []).append((sign * v, r[-1]))
    for N in a.topn:
        for lbl, cond in (("IS", lambda d: d < SPLIT), ("OOS", lambda d: d >= SPLIT)):
            dayrets = []
            for d, arr in byday.items():
                if not cond(d) or len(arr) < N * 3:
                    continue
                arr.sort(key=lambda x: -x[0])
                dayrets.append(sum(x[1] for x in arr[:N]) / N)
            if not dayrets:
                continue
            gross = statistics.fmean(dayrets)
            net = gross - COST
            eq = 1.0
            for x in dayrets:
                eq *= (1 + x - COST)
            ann = (eq ** (252 / len(dayrets)) - 1) * 100 if dayrets else 0
            print(f"  N={N:<3d}{lbl}: {len(dayrets):4d}天 日均毛 {gross*100:+.4f}% "
                  f"净 {net*100:+.4f}% 日胜率 {sum(1 for x in dayrets if x>COST)/len(dayrets)*100:4.1f}% "
                  f"累计 {((eq-1)*100):+7.1f}% 年化 {ann:+7.1f}%")
    return 0


if __name__ == "__main__":
    sys.exit(main())
