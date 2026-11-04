# -*- coding: utf-8 -*-
"""双因子交互扫描：在**可成交域内**检验「融资余额 × 筹码」等组合是否有条件效应。

动机（用户 2026-11-04）
  单因子常无效，但**条件组合**可能有：例如「融资余额变化」单独看是噪声，
  而「融资余额上升 + 筹码集中」可能是有效子集。单因子扫描会漏掉这类结构。

设计
  域：成交额≥2亿 / 流通盘≥30亿 / 当日涨幅 -1~7% / 非涨停（与 find_low_absorb 同门槛）
  因子：
    m20    融资余额 20 交易日变化率（rzye_t / rzye_{t-20} − 1）
    mratio 融资余额 / 流通市值（杠杆水平）
    c85    cost85_dev（上方套牢盘位置，越大越薄）
    conc   cost85_dev − cost15_dev（筹码带宽，越大越分散）
  前瞻：T+1 开盘买入 → T+5 收盘卖出
  分组：每因子按**样本内(IS)三分位**切 low/mid/high，同一组阈值**套用到 OOS**（避免前视）
  输出：3×3 网格的 Δ（相对同窗口域均值）与样本数，标出「两窗口同号且 |Δ|≥0.30pp」的格子。

注意
  · 只做**描述性扫描**，不是策略回测；格子内的 Δ 需再用组合回测验证。
  · 融资数据缺失的票直接跳过（不补零，避免把"没数据"当成"余额为 0"）。
"""
from __future__ import annotations

import itertools
import os
import pickle
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from quant.screen.domain import Domain   # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
MKT = ROOT / "data" / "backtest" / "cache" / "marketx_20240102_20261027.pkl"
CHIPS = ROOT / "data" / "backtest" / "cache" / "alt_chips_20240102_20261009.pkl"
MARGIN = ROOT / "data" / "margin" / "margin.pkl"
SPLIT = "20250701"
HOLD = int(os.environ.get("PAIR_HOLD", "5"))   # 前瞻持有交易日数（5/20）
MIN_CELL = 300            # 每格子最少样本
MIN_DELTA = 0.30          # 判定阈值（pp，5 日）


def tercile(vals, qs=(1/3, 2/3)):
    v = np.array([x for x in vals if x is not None and np.isfinite(x)])
    if len(v) < 100:
        return None
    return tuple(float(np.quantile(v, q)) for q in qs)


def bucket(x, th):
    if th is None or x is None or not np.isfinite(x):
        return None
    return 0 if x <= th[0] else (1 if x <= th[1] else 2)


def main() -> int:
    mkt = pickle.load(open(MKT, "rb"))
    chips = pickle.load(open(CHIPS, "rb"))["rows"]
    margin = pickle.load(open(MARGIN, "rb"))
    days = sorted(mkt)
    di = {d: i for i, d in enumerate(days)}

    # ---------- 1) 采样：只收域内 + 四因子齐全 ----------
    dom = Domain.load(days)
    print(f"[domain] 题材成分 {len(dom.members)} 只 · ST 采样 {len(dom.st)} 个月")
    recs = []   # (date, m20, mratio, c85, conc, ret5)
    for i in range(21, len(days) - HOLD - 1):
        d, d20 = days[i], days[i - 20]
        m_t, m_20 = margin.get(d) or {}, margin.get(d20) or {}
        ch = chips.get(d) or {}
        for c, b in (mkt.get(d) or {}).items():
            try:
                amt = float(b.get("amount") or 0) / 1e5
                circ = float(b.get("circ_mv") or 0) / 1e4
                pct = float(b.get("pct_chg") or 0)
            except (TypeError, ValueError):
                continue
            if not (amt >= 2 and circ >= 30 and -1 <= pct <= 7 and pct < 9.5):
                continue
            if not dom.in_domain(c, d):      # ★ 真实域：主板 ∩ 非ST ∩ 题材成分
                continue
            r_t, r_20 = m_t.get(c), m_20.get(c)
            if not r_t or not r_20:
                continue
            cc = ch.get(c)
            if not cc:
                continue
            b0 = (mkt.get(days[i + 1]) or {}).get(c)
            b1 = (mkt.get(days[i + HOLD]) or {}).get(c)
            if not b0 or not b1 or not b0.get("open") or not b1.get("close"):
                continue
            ret = float(b1["close"]) / float(b0["open"]) - 1
            recs.append((d, float(r_t) / float(r_20) - 1,
                         float(r_t) / (circ * 1e4) if circ > 0 else np.nan,
                         float(cc[1]), float(cc[1]) - float(cc[0]), ret))
    print(f"域内且四因子齐全样本: {len(recs):,}")

    is_rec = [r for r in recs if r[0] < SPLIT]
    oos_rec = [r for r in recs if r[0] >= SPLIT]
    base = {"is": float(np.mean([r[5] for r in is_rec])),
            "oos": float(np.mean([r[5] for r in oos_rec]))}
    print(f"域均值: IS {base['is']*100:+.3f}%  OOS {base['oos']*100:+.3f}%\n")

    names = ["m20", "mratio", "c85", "conc"]
    idx = {"m20": 1, "mratio": 2, "c85": 3, "conc": 4}
    # IS 三分位阈值，套用到两窗口
    th = {}
    for nm in names:
        th[nm] = tercile([r[idx[nm]] for r in is_rec])
        if th[nm] is None:
            print(f"⚠ {nm} 样本不足，跳过")
    print("IS 三分位阈值:", {k: tuple(round(x, 4) for x in v) if v else None for k, v in th.items()})

    def grid(a, b):
        out = {}
        for w, rs in (("is", is_rec), ("oos", oos_rec)):
            g = {}
            for r in rs:
                ba, bb = bucket(r[idx[a]], th[a]), bucket(r[idx[b]], th[b])
                if ba is None or bb is None:
                    continue
                g.setdefault((ba, bb), []).append(r[5])
            out[w] = {k: (len(v), float(np.mean(v)) * 100 - base[w] * 100)
                      for k, v in g.items()}
        return out

    pairs = list(itertools.combinations(names, 2))
    for a, b in pairs:
        g = grid(a, b)
        print(f"\n=== {a} × {b} ===  （格子=Δpp，样本 IS/OOS）")
        hdr = "         " + "".join(f"{b}{k:<6d}" for k in (0, 1, 2))
        print(hdr)
        hits = []
        for ia in (0, 1, 2):
            line = f"  {a}{ia:<6d}"
            for ib in (0, 1, 2):
                i_cell = g["is"].get((ia, ib))
                o_cell = g["oos"].get((ia, ib))
                if not i_cell or not o_cell or i_cell[0] < MIN_CELL or o_cell[0] < MIN_CELL:
                    line += f"{'—':>8s}"
                    continue
                di_, do_ = i_cell[1], o_cell[1]
                mark = ""
                if di_ * do_ > 0 and abs(di_) >= MIN_DELTA and abs(do_) >= MIN_DELTA:
                    mark = "★"
                    hits.append((a, ia, b, ib, di_, do_, i_cell[0], o_cell[0]))
                line += f"{di_:>+5.2f}/{do_:>+5.2f}{mark} "
            print(line)
        for h in hits:
            _, ia, _b, ib, di_, do_, ni, no = h
            print(f"   ★ {'低中高'[ia]}×{'低中高'[ib]}: IS {di_:+.2f}pp(n={ni}) OOS {do_:+.2f}pp(n={no})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
