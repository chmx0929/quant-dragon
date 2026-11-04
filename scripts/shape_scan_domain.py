# -*- coding: utf-8 -*-
"""在**可成交域内**系统扫描 K 线/量价形态，IS/OOS 双窗口筛选。

为什么这样设计（2026-11-04 教训）
  N 回马枪在全市场 +15.49pp，但在低吸域只剩 52 笔且转负 —— 因为它的强效应集中在
  「当日涨幅>7% 或 小盘低成交」的票，正是策略不买的位置。
  ⇒ 找形态必须**先锁定可成交域**，再看形态在该域内还剩多少增量。

可成交域（与 find_low_absorb 同门槛，只用 T 日及以前数据）
  成交额 ≥ 2 亿、流通盘 ≥ 30 亿、当日涨幅 ∈ [-1%, 7%]、非涨停（涨幅 <9.5%）

前瞻收益
  入场 T+1 开盘价；离场 T+5 / T+20 收盘价

统计
  Δ = 命中组均值 − 同日域内未命中组均值（Welch t）
  分 IS（2024-01~2025-06）与 OOS（2025-07~2026-10）两窗口，**要求同号且两窗口 |t|>2** 才算通过。
"""
from __future__ import annotations

import pickle
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from quant.screen.domain import Domain   # noqa: E402

MKT = ROOT / "data" / "backtest" / "cache" / "marketx_20240102_20261027.pkl"
SPLIT = "20250701"          # IS: < SPLIT；OOS: >= SPLIT


def welch_t(m1, v1, n1, m0, v0, n0):
    if n1 < 30 or n0 < 30:
        return 0.0
    se = (v1 / n1 + v0 / n0) ** 0.5
    return (m1 - m0) / se if se > 0 else 0.0


def main() -> int:
    mkt = pickle.load(open(MKT, "rb"))
    days = sorted(mkt)
    dti = {d: i for i, d in enumerate(days)}
    # 反转：code -> 按时间升序的 bar 列表
    series: dict[str, list[tuple[int, dict]]] = {}
    for i, d in enumerate(days):
        for c, b in (mkt.get(d) or {}).items():
            series.setdefault(c, []).append((i, b))

    PATTERNS = [
        "下影长(锤子)", "上影长", "阳包阴", "十字星", "量比≥2", "缩量(≤0.7)",
        "价涨量增", "贴近MA20(±1%)", "连续5日站上MA20", "创20日新高",
        "放量上穿MA20", "pos60低(<0.3)", "pos60高(>0.8)", "5日振幅收敛",
        "三连阳", "小幅高开1~3%", "近3日有涨停", "MA20上行且站上",
    ]
    # 累加器：每形态 × 每窗口 × (命中组/对照组)
    acc = {p: {w: {"h": [0, 0.0, 0.0, 0], "c": [0, 0.0, 0.0, 0]} for w in ("is", "oos")}
           for p in PATTERNS}

    def add(p, w, grp, v):
        a = acc[p][w][grp]
        a[0] += 1
        a[1] += v
        a[2] += v * v
        if v > 0:
            a[3] += 1

    dom = Domain.load(days)
    print(f"[domain] 题材成分 {len(dom.members)} 只 · ST 采样 {len(dom.st)} 个月")
    scanned = 0
    for c, rows in series.items():
        if len(rows) < 30:
            continue
        idx = np.array([r[0] for r in rows], dtype=np.int32)
        o = np.array([float(r[1].get("open") or 0) for r in rows])
        h = np.array([float(r[1].get("high") or 0) for r in rows])
        l = np.array([float(r[1].get("low") or 0) for r in rows])
        cl = np.array([float(r[1].get("close") or 0) for r in rows])
        amt = np.array([float(r[1].get("amount") or 0) for r in rows])
        pct = np.array([float(r[1].get("pct_chg") or 0) for r in rows])
        circ = np.array([float(r[1].get("circ_mv") or 0) for r in rows])
        n = len(rows)

        # 前瞻收益（T+1 开盘 → T+5/T+20 收盘），用全局日索引对齐
        fwd = {}
        for N in (5,):
            fw = np.full(n, np.nan)
            for k in range(n):
                j = int(idx[k]) + N
                if j >= len(days):
                    continue
                b0 = (mkt.get(days[int(idx[k]) + 1]) or {}).get(c)
                b1 = (mkt.get(days[j]) or {}).get(c)
                if b0 and b1 and b0.get("open") and b1.get("close"):
                    fw[k] = float(b1["close"]) / float(b0["open"]) - 1
            fwd[N] = fw

        # 域过滤
        amt5 = np.array([amt[max(0, k - 4):k + 1].mean() for k in range(n)])
        ma20 = np.array([cl[max(0, k - 19):k + 1].mean() for k in range(n)])
        body = np.abs(cl - o)
        rng = np.maximum(h - l, 1e-9)
        up_sh = h - np.maximum(o, cl)
        dn_sh = np.minimum(o, cl) - l
        vr = np.where(amt5 > 0, amt / np.maximum(amt5, 1e-9), 0)

        # 从 k=60 开始：pos60 需要完整 60 根 bar，避免负索引取到空切片
        for k in range(60, n - 21):
            d0 = days[int(idx[k])]
            if not (amt[k] / 1e5 >= 2 and circ[k] / 1e4 >= 30
                    and -1 <= pct[k] <= 7 and pct[k] < 9.5):
                continue
            if not dom.in_domain(c, d0):      # ★ 真实域：主板 ∩ 非ST ∩ 题材成分
                continue
            v = fwd[5][k]
            if not np.isfinite(v):
                continue
            scanned += 1
            d = days[int(idx[k])]
            w = "is" if d < SPLIT else "oos"
            # 各形态判定
            flags = {
                "下影长(锤子)": dn_sh[k] >= 2 * max(body[k], 1e-9) and cl[k] >= o[k],
                "上影长": up_sh[k] >= 2 * max(body[k], 1e-9),
                "阳包阴": (cl[k] > o[k] and cl[k - 1] < o[k - 1]
                            and cl[k] >= o[k - 1] and o[k] <= cl[k - 1]),
                "十字星": body[k] / rng[k] <= 0.10,
                "量比≥2": vr[k] >= 2.0,
                "缩量(≤0.7)": 0 < vr[k] <= 0.7,
                "价涨量增": pct[k] > 0 and vr[k] >= 1.2,
                "贴近MA20(±1%)": abs(cl[k] / ma20[k] - 1) <= 0.01 if ma20[k] > 0 else False,
                "连续5日站上MA20": bool(np.all(cl[k - 4:k + 1] > ma20[k - 4:k + 1])),
                "创20日新高": cl[k] > float(np.max(cl[k - 19:k])),
                "放量上穿MA20": (cl[k] > ma20[k] and cl[k - 1] <= ma20[k - 1] and vr[k] >= 1.5),
                "pos60低(<0.3)": ((cl[k] - float(np.min(l[k - 59:k + 1])))
                                  / max(float(np.max(h[k - 59:k + 1])) - float(np.min(l[k - 59:k + 1])), 1e-9) < 0.3),
                "pos60高(>0.8)": ((cl[k] - float(np.min(l[k - 59:k + 1])))
                                  / max(float(np.max(h[k - 59:k + 1])) - float(np.min(l[k - 59:k + 1])), 1e-9) > 0.8),
                "5日振幅收敛": ((rng[k - 4:k + 1].mean()) / max(rng[k - 19:k + 1].mean(), 1e-9) <= 0.7),
                "三连阳": bool(np.all(cl[k - 2:k + 1] > o[k - 2:k + 1])),
                "小幅高开1~3%": (cl[k - 1] > 0 and 1.0 <= (o[k] / cl[k - 1] - 1) * 100 <= 3.0
                                 and cl[k] > o[k]),
                "近3日有涨停": bool(np.any(pct[k - 3:k] >= 9.5)),
                "MA20上行且站上": (ma20[k] > ma20[k - 5] and cl[k] > ma20[k]),
            }
            for p in PATTERNS:
                add(p, w, "h" if flags[p] else "c", v)

    print(f"可成交域样本: {scanned:,}  （IS: <{SPLIT}，OOS: >={SPLIT}）")
    print(f"口径：T+1 开盘买入 → T+5 收盘卖出；Δ = 命中组 − 同域未命中组\n")
    hdr = (f"{'形态':16s}{'IS_n':>7s}{'IS_Δ':>8s}{'IS_t':>7s}"
           f"{'OOS_n':>8s}{'OOS_Δ':>8s}{'OOS_t':>7s}  判定")
    print(hdr)
    print("-" * len(hdr))
    rows_out = []
    for p in PATTERNS:
        rec = {}
        for w in ("is", "oos"):
            hn, hs, hss, hw = acc[p][w]["h"]
            cn, cs, css, cw = acc[p][w]["c"]
            mh = hs / hn if hn else 0.0
            vh = max(hss / hn - mh * mh, 0.0) if hn else 0.0
            mc = cs / cn if cn else 0.0
            vc = max(css / cn - mc * mc, 0.0) if cn else 0.0
            rec[w] = {"n": hn, "d": (mh - mc) * 100, "t": welch_t(mh, vh, hn, mc, vc, cn),
                      "win": hw / hn * 100 if hn else 0.0}
        ok = (rec["is"]["n"] >= 100 and rec["oos"]["n"] >= 100
              and abs(rec["is"]["t"]) > 2 and abs(rec["oos"]["t"]) > 2
              and rec["is"]["d"] * rec["oos"]["d"] > 0)
        verdict = "★通过" if ok else ""
        rows_out.append((p, rec, ok))
        print(f"{p:16s}{rec['is']['n']:>7d}{rec['is']['d']:>+8.2f}{rec['is']['t']:>7.1f}"
              f"{rec['oos']['n']:>8d}{rec['oos']['d']:>+8.2f}{rec['oos']['t']:>7.1f}  {verdict}")
    print()
    passed = [p for p, _r, ok in rows_out if ok]
    print(f"通过双窗口检验的形态：{passed if passed else '无'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
