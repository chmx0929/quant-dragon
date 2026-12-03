#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""题材阶段闸门回测：有闸门 vs 无闸门（2026-11-17 用户要求）。

做法（题材层面，不重建个股选股）：
  1) 用 marketx 日线 + 当前成分映射，算每个题材每日的「等权指数」与涨停统计；
  2) 按 quant/limit_up/stage.py 的口径**近似**判定阶段（启动/发酵/加速/高潮/分歧/退潮）；
  3) 统计各阶段「未来 3 日」等权涨幅；并做组合模拟：
       有闸门 = 只买 启动/发酵/加速；无闸门 = 全买；
     每日等权再平衡，比较年化与最大回撤。

已知近似：板块指数用成分等权合成（生产用同花顺指数）；连板数用连续涨停日近似。
输出：data/backtest/stage_gate_backtest.json
"""
from __future__ import annotations

import json
import pickle
import sys
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

CACHE = ROOT / "data" / "backtest" / "cache"
MAP = ROOT / "data" / "theme_map" / "stock_themes_20261116.json"
OUT = ROOT / "data" / "backtest" / "stage_gate_backtest.json"
START = "20250101"
MIN_MEMBERS = 8
COST = 0.0013


def is_star(code):
    return code.startswith(("300", "301", "688", "689", "8", "4"))


def main():
    mkt = pickle.loads(sorted(CACHE.glob("marketx_20220104_*.pkl"))[-1].read_bytes())
    days = [d for d in sorted(mkt) if d >= START]
    if len(days) < 60:
        print("样本不足", file=sys.stderr)
        return 2
    mp = json.loads(MAP.read_text(encoding="utf-8"))
    theme_members = {}
    for code, tags in mp.items():
        if not code.endswith((".SH", ".SZ")):
            continue
        for t in tags:
            theme_members.setdefault(t, []).append(code)
    themes = {t: sorted(c) for t, c in theme_members.items() if len(c) >= MIN_MEMBERS}
    print("题材", len(themes), "| 交易日", len(days))

    # 预取：每只股票每天的 pct_chg / close / high / pre_close
    codes_needed = sorted({c for cs in themes.values() for c in cs})
    print("涉及股票", len(codes_needed))
    px_close = {}
    px_open = {}
    px_high = {}
    px_pre = {}
    for c in codes_needed:
        cl, op, hi, pre = [], [], [], []
        for d in days:
            q = (mkt.get(d) or {}).get(c) or {}
            try:
                cl.append(float(q["close"]))
                op.append(float(q["open"]))
                hi.append(float(q["high"]))
                pre.append(float(q.get("pre_close") or 0))
            except (KeyError, TypeError, ValueError):
                cl.append(np.nan); op.append(np.nan); hi.append(np.nan); pre.append(np.nan)
        px_close[c] = np.array(cl)
        px_open[c] = np.array(op)
        px_high[c] = np.array(hi)
        px_pre[c] = np.array(pre)

    n_days = len(days)
    fwd3 = {}
    stage_cnt = {}
    daily_ret = {}
    for th, mem in themes.items():
        pct = []
        lim = []
        broken = []
        for d_i in range(n_days):
            ps, lm, br = [], 0, 0
            for c in mem:
                cl = px_close[c][d_i]; pr = px_pre[c][d_i]; hi = px_high[c][d_i]
                if not np.isfinite(cl) or not np.isfinite(pr) or pr <= 0:
                    continue
                p = cl / pr - 1
                ps.append(p)
                thr = 0.198 if is_star(c) else 0.098
                lim_px = pr * (1 + thr)
                touched = np.isfinite(hi) and hi >= lim_px * 0.999
                if p >= thr:
                    lm += 1
                elif touched:
                    br += 1
            pct.append(float(np.mean(ps)) if ps else np.nan)
            lim.append(lm)
            broken.append(br)
        pct = np.array(pct)
        daily_ret[th] = pct
        idxv = np.cumprod(1 + np.nan_to_num(pct, nan=0.0))
        ma20 = np.convolve(idxv, np.ones(20) / 20, mode="full")[:n_days]
        above = np.where(np.isfinite(ma20), idxv > ma20, False)
        lim = np.array(lim)
        brk = np.array(broken)
        f = np.full(n_days, np.nan)
        for i in range(n_days - 3):
            r = 1.0
            ok = True
            for k in range(1, 4):
                v = pct[i + k]
                if not np.isfinite(v):
                    ok = False; break
                r *= (1 + v)
            if ok:
                f[i] = r - 1
        fwd3[th] = f
        st = []
        for i in range(n_days):
            cnt = int(lim[i]); prev = int(lim[i - 1]) if i else 0
            broken_ratio = brk[i] / max(cnt + brk[i], 1)
            if cnt == 0 and prev > 0:
                s = "退潮期"
            elif cnt >= 10:
                s = "高潮期"
            elif cnt >= 6:
                s = "加速期"
            elif broken_ratio >= 0.4 and cnt >= 3:
                s = "分歧期"
            elif cnt >= 3:
                s = "发酵期"
            elif cnt in (1, 2) and above[i]:
                s = "启动期"
            elif cnt in (1, 2):
                s = "发酵期"
            else:
                s = "无涨停"
            st.append(s)
        stage_cnt[th] = st

    # 阶段 → 未来3日
    buckets = {}
    for th in themes:
        for i in range(n_days - 3):
            s = stage_cnt[th][i]
            v = fwd3[th][i]
            if s == "无涨停" or not np.isfinite(v):
                continue
            buckets.setdefault(s, []).append(v)
    # ★ 2026-11-17：池化均值会被题材自身波动污染；补“同题材内去均值”。
    #   若阶段有信息，同一题材的启动/发酵应高于该题材自己的均值。
    within = {}
    by_year = {}
    for th in themes:
        vals = [fwd3[th][i] for i in range(n_days - 3)
                if np.isfinite(fwd3[th][i]) and stage_cnt[th][i] != "无涨停"]
        if not vals:
            continue
        base = float(np.mean(vals))
        for i in range(n_days - 3):
            st = stage_cnt[th][i]
            v = fwd3[th][i]
            if st == "无涨停" or not np.isfinite(v):
                continue
            within.setdefault(st, []).append(float(v) - base)
            by_year.setdefault(days[i][:4], {}).setdefault(st, []).append(float(v))

    def _stat(rr):
        a = np.asarray(rr, dtype=float)
        if not len(a):
            return {"n": 0}
        se = float(a.std(ddof=1) / np.sqrt(len(a))) if len(a) > 1 else 0.0
        return {"n": len(a), "mean_pct": round(100 * float(a.mean()), 3),
                "t": round(float(a.mean()) / se, 2) if se else None}

    out = {"generated_at": datetime.now().isoformat(timespec="seconds"),
           "window": [days[0], days[-1]], "n_themes": len(themes), "stages": {},
           "stages_within_theme": {k: _stat(v) for k, v in within.items()},
           "stages_by_year": {y: {k: _stat(v) for k, v in d.items()}
                              for y, d in sorted(by_year.items())}}
    print("\n阶段 → 未来 3 日等权涨幅：")
    for s in ("启动期", "发酵期", "加速期", "分歧期", "高潮期", "退潮期"):
        rr = buckets.get(s) or []
        if not rr:
            continue
        m = float(np.mean(rr)); hit = float(np.mean([1 if x > 0 else 0 for x in rr]))
        out["stages"][s] = {"n": len(rr), "fwd3_pct": round(100 * m, 3),
                            "up_pct": round(100 * hit, 1)}
        print("  %-4s n=%6d 未来3日均值 %+6.3f%%  上涨占比 %5.1f%%" % (s, len(rr), 100 * m, 100 * hit))
    print("\n同题材内去均值（阶段 - 该题材自身均值）：")
    for s in ("启动期", "发酵期", "加速期", "分歧期", "高潮期", "退潮期"):
        z = out["stages_within_theme"].get(s)
        if z and z.get("n"):
            print("  %-4s n=%6d 均值 %+6.3f%%  t=%s" % (s, z["n"], z["mean_pct"], z["t"]))

    # 组合：有闸门 vs 无闸门（每日等权，持 1 日再平衡）
    # ★ 持仓模型：每日选出的题材等权买入，持有 3 个交易日（与生产一致），
    #   因此任一天组合 = 近 3 天三批仓位各 1/3；成本按单笔 26bp 分摊到 3 天。
    def curve(keep):
        sel_by_day = []
        for i in range(1, n_days):
            sel_by_day.append([th for th in themes
                               if stage_cnt[th][i - 1] in keep and np.isfinite(daily_ret[th][i])])
        rets = []
        for i in range(1, n_days):
            parts = []
            for lag in (1, 2, 3):
                j = i - lag
                if j < 1:
                    continue
                sel = sel_by_day[j - 1] if j - 1 < len(sel_by_day) else []
                if sel:
                    parts.append(float(np.mean([daily_ret[th][i] for th in sel])))
            if not parts:
                rets.append(0.0)
                continue
            rets.append(float(np.mean(parts)) - COST * 2 / 3.0)
        eq = np.cumprod(1 + np.array(rets))
        peak = np.maximum.accumulate(eq)
        mdd = float(np.max((peak - eq) / peak)) if len(eq) else 0.0
        years = len(rets) / 244.0
        ann = (eq[-1] ** (1 / years) - 1) if years > 0 and eq[-1] > 0 else -1
        return {"total_pct": round(100 * (eq[-1] - 1), 2), "ann_pct": round(100 * ann, 2),
                "mdd_pct": round(100 * mdd, 2), "days": len(rets)}
    buyable = ("启动期", "发酵期", "加速期")
    allst = ("启动期", "发酵期", "加速期", "分歧期", "高潮期", "退潮期")
    out["gate_on"] = curve(buyable)
    out["gate_off"] = curve(allst)
    out["gate_only_ferment"] = curve(("发酵期",))
    print("\n组合（每日等权、单边13bp）：")
    print("  有闸门(启动/发酵/加速) ", out["gate_on"])
    print("  无闸门(全阶段)         ", out["gate_off"])
    print("  只买发酵期             ", out["gate_only_ferment"])
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print("OK", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())