#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""★「鹊桥相会」战法实证检验（2026-10-12）—— 把一段经验描述变成可证伪的命题。

被检验的原命题（用户提供的教材原文，逐条对照）
----------------------------------------------
  第一步：底部/阶段低位出现**第一个**涨停板，留下**向上跳空缺口**
  第二步：借涨停之力**涨一波**（证明不是骗线）
  第三步：随后回调，成交量**持续萎缩**
  第四步：股价回到**第一个涨停板留下的缺口**位置附近
  第五步：缺口附近**企稳**（不补缺口 / 微补后立刻收回），出现**止跌信号**，二次起爆
  买点一（最推荐）：**阳盖阴 + 放量**（换手明显放大）
  量能密码：**缩量回踩是桥，放量回踩是坑**

★ 教材里的每个词都是主观的（"低位""涨一波""持续缩量""企稳"）。本脚本把它们
  **逐条钉成数值判据**，写进 `PARAMS`，任何人都能改一个数重跑 —— 这是"可证伪"的前提。
  凡是靠调参数才能成立的结论，都要在报告里标成 `参数敏感`（纪律 6：网格扩容会涌现假冠军）。

★ 必须有**对照组**（纪律 20：不能只报最好的一头）：
    · `无买点·仅回踩到缺口`  —— 不做买点筛选，检验"买点一"到底有没有额外贡献
    · `阳盖阴但缩量`        —— 检验"必须放量"这条
    · `放量下跌(假桥)`      —— 教材说"放量回踩是坑"，把它单列出来看是不是真的更差
    · **全市场等权基准**     —— 所有收益都同时报"超额"，避免把 beta 当 alpha（纪律 18）

★ 不改变任何策略参数（纪律 31 策略冻结期）；本脚本只产出研究结论，不接线上。

数据
----
  data/backtest/cache/marketx_{start}_{end}.pkl   全市场日线（date -> code -> bar）
  data/backtest/cache/limits_{start}_{end}.pkl    当日涨停代码集（date -> set）
  ★ 全部为**可重建的缓存**，不联网。

输出
----
  data/backtest/queqiao_study.json

用法
----
    E:/anaconda3/python.exe scripts/backtest_queqiao.py
    E:/anaconda3/python.exe scripts/backtest_queqiao.py --start 20240102 --end 20261009
"""
from __future__ import annotations

import argparse
import json
import pickle
import re
import statistics
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config.settings import DATA_DIR  # noqa: E402

CACHE_DIR = DATA_DIR / "backtest" / "cache"
OUT_FILE = DATA_DIR / "backtest" / "queqiao_study.json"
OUT_SIGNALS = DATA_DIR / "backtest" / "queqiao_signals.json"


def params_fingerprint(P: dict) -> str:
    """口径指纹 = 参数表的规范化 sha1（纪律 10：派生件命中要比对指纹，不只看文件存在）。"""
    import hashlib
    blob = json.dumps(P, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()

# ── 对教材模糊词的**数值化**（每条都可单独改动并重跑） ──────────────────────
PARAMS = {
    # 「底部/阶段低位」：涨停日的高点 ≤ 前 LOOKBACK 日最低价 × BOTTOM_MULT
    "lookback_low": 120,
    "bottom_mult": 1.35,
    # 「第一个涨停」：此前 FRESH_DAYS 个交易日内无涨停
    "fresh_days": 60,
    # 「涨一波」：涨停后 RISE_WIN 日内，最高价 ≥ 涨停日最高价 × RISE_MULT
    "rise_win": 40,
    "rise_mult": 1.08,
    # 「回到缺口附近」：自阶段高点起 PB_WIN 日内，最低价 ≤ 缺口下沿 × NEAR_GAP
    #   缺口 = [涨停前一日最高价, 涨停日最低价]
    "pb_win": 120,
    "near_gap": 1.03,
    # 「回调缩量」：回调期平均换手 ≤ 涨停日换手 × SHRINK_MAX ⇒ 缩量；≥ SHRINK_MAX  ⇒ 放量
    "shrink_max": 0.60,
    # 买点一「阳盖阴 + 放量」：当日放量倍数 ≥ VOL_EXPAND × 回调均换手
    "vol_expand": 1.5,
    # ★ 买点搜索窗：首次触及缺口后 BUY_WIN 个交易日内出现的买点都算
    #   （第一版只认"首次触及当天"，买点一只命中 2 例 ⇒ 那是**信号日定义太窄**，
    #     不是战法无效。教材说的是"回到缺口附近企稳后出现买点"，本来就允许几天。）
    "buy_win": 5,
    # 前瞻收益窗口（交易日）
    "horizons": [5, 20, 60, 120],
    # 最小成交额（千元）过滤：剔除流动性极差的票（与线上 2 亿门槛同量级，但研究用更宽）
    "min_amount_k": 50_000.0,
}

#: 教材「今晚四个学习案例」
CASE_CODES = {
    "300378.SZ": "鼎捷数智", "300788.SZ": "中信出版",
    "603888.SH": "新华网", "603068.SH": "博通集成",
}

BAR_KEYS = ("open", "high", "low", "close", "pct_chg", "turnover_rate", "amount", "circ_mv")


def _find_cache(prefix: str, start: str, end: str) -> Path:
    """按**窗口精确匹配**取缓存（不用 mtime —— 纪律 22）。"""
    exact = CACHE_DIR / f"{prefix}_{start}_{end}.pkl"
    if exact.exists():
        return exact
    pat = re.compile(rf"^{prefix}_(\d{{8}})_(\d{{8}})\.pkl$")
    cands = []
    for p in sorted(CACHE_DIR.glob(f"{prefix}_*.pkl")):
        m = pat.match(p.name)
        if m:
            cands.append((m.group(1), m.group(2), p))
    if not cands:
        raise SystemExit(f"缺少缓存 {CACHE_DIR}/{prefix}_{start}_{end}.pkl —— "
                         f"请先跑 scripts/backtest_ab_tx.py 生成")
    # 覆盖目标窗口者优先；否则取窗口末日最大者（确定性 tiebreak：文件名）
    cover = [c for c in cands if c[0] <= start and c[1] >= end]
    pool = cover or cands
    pool.sort(key=lambda c: (c[1], c[2].name))
    return pool[-1][2]


def _latest_cached_end() -> str:
    """未传 `--end` 时取本地缓存窗口的**最晚末日**（纪律 13：不得硬编码「当前时点」字段）。

    与 `backtest_feasible_gate.py` 同口径：`--end` 缺省动态解析，而不是钉一个
    `default="20261009"` —— 钉住之后数据往后长、脚本却仍停在旧日期，属静默失效。
    """
    pat = re.compile(r"^marketx_(\d{8})_(\d{8})\.pkl$")
    ends = [m.group(2) for p in CACHE_DIR.glob("marketx_*.pkl")
            for m in [pat.match(p.name)] if m]
    if not ends:
        raise SystemExit(f"缺少缓存 {CACHE_DIR}/marketx_*.pkl —— "
                         f"请先跑 scripts/backtest_ab_tx.py 生成")
    return max(ends)


def load_market(path: Path) -> dict:
    with path.open("rb") as f:
        return pickle.load(f)


def build_series(market: dict):
    """把 date->code->bar 转成 code->[(day_idx, o,h,l,c,pct,tor,amt,cv), ...]（按日升序）。"""
    days = sorted(market.keys())
    didx = {d: i for i, d in enumerate(days)}
    series: dict[str, list[tuple]] = defaultdict(list)
    for d in days:
        i = didx[d]
        for code, b in market[d].items():
            try:
                series[code].append((
                    i, float(b["open"]), float(b["high"]), float(b["low"]),
                    float(b["close"]), float(b.get("pct_chg") or 0.0),
                    float(b.get("turnover_rate") or 0.0), float(b.get("amount") or 0.0),
                    float(b.get("circ_mv") or 0.0)))
            except (KeyError, TypeError, ValueError):
                continue
    return days, didx, series


def build_bench(days: list[str], market: dict, codes: list[str], P: dict):
    """★ 基准：**同窗口全市场可交易票的前瞻收益截面 center**（逐日、逐期限）。

    为什么不用「按日均收益累乘的等权指数」（第一版就是这么写的，已推翻）：
      · 等权指数在**均值**上对极端值极敏感：新股上市首日、停牌复牌日的 `pct_chg`
        会大幅抬高均值 ⇒ 指数被系统性高估 ⇒ 所有信号的"超额"被系统性压低
        （实测第一版超额随期限单调恶化到 −9.9%@60日，这是**基准偏差的形状**，
         不是形态的结论）。
      · 本研究的统计量是**中位数**，基准也必须是**中位数**才可比。
    因此这里直接构造「日期×期限 → 全市场前瞻收益的截面均值 / 中位数」，
    并且**只统计当日成交额达标的票**（与信号侧的流动性门槛一致，避免拿僵尸股当基准）。

    返回 {h: (mean_arr, med_arr)}，索引为**全局日索引**。
    """
    col = {c: j for j, c in enumerate(codes)}
    n, m = len(days), len(codes)
    C = np.full((n, m), np.nan, dtype=np.float32)
    AMT = np.zeros((n, m), dtype=np.float32)
    for i, d in enumerate(days):
        for c, b in market[d].items():
            j = col.get(c)
            if j is None:
                continue
            try:
                C[i, j] = float(b["close"])
                AMT[i, j] = float(b.get("amount") or 0.0)
            except (TypeError, ValueError):
                continue
    C[(C <= 0)] = np.nan
    C[AMT < P["min_amount_k"]] = np.nan       # 流动性门槛，与信号侧同源
    out = {}
    for h in P["horizons"]:
        if h >= n:
            out[h] = (np.zeros(n), np.zeros(n))
            continue
        R = C[h:] / C[: n - h] - 1.0
        r = np.where(np.isfinite(R), R, np.nan)
        mean_arr = np.full(n, np.nan)
        med_arr = np.full(n, np.nan)
        mean_arr[: n - h] = np.nanmean(r, axis=1)
        med_arr[: n - h] = np.nanmedian(r, axis=1)
        out[h] = (mean_arr, med_arr)
    return out


# ─────────────────────────── 形态识别 ───────────────────────────

def detect_code(code: str, bars: list[tuple], limit_idx: set[int],
                n_days: int, P: dict) -> list[dict]:
    """在一只票的日线上找「鹊桥相会」信号。返回信号列表（每个信号带特征与买点标签）。

    买点判定分两段（第一版把两段混在一起，导致买点一只命中 2 例 —— 已修正）：
      · `d0` = **首次**回踩到缺口附近的那一天（形态成立时点）
      · `d`  = 在 [d0, d0+BUY_WIN) 内**按优先级**找到的买点日
               优先级：买点一（阳盖阴+放量）> 阳盖阴但缩量 > 买点三（补缺口买阴）
               窗口内一个买点都没有 ⇒ 落入 **对照组**「无买点·仅回踩到缺口」
    """
    out: list[dict] = []
    o, h, l, c, tor, amt = 1, 2, 3, 4, 6, 7
    LK, FM = P["lookback_low"], P["bottom_mult"]
    FRESH, RW, RM = P["fresh_days"], P["rise_win"], P["rise_mult"]
    PW, NG, SM = P["pb_win"], P["near_gap"], P["shrink_max"]
    VE, BW = P["vol_expand"], P["buy_win"]

    pos_of = {t: k for k, t in enumerate(limit_idx)}
    for t in sorted(limit_idx):
        k = pos_of[t]
        if t < LK or t + 1 >= n_days:
            continue
        # ① 必须**留向上跳空缺口**：当日最低价 > 前一日最高价
        if bars[t][l] <= bars[t - 1][h]:
            continue
        # ② 「第一个涨停」：此前 FRESH 日内无涨停
        if any(t - j in limit_idx for j in range(1, FRESH + 1)):
            continue
        # ③ 「底部/阶段低位」
        lo_win = min(bars[j][l] for j in range(t - LK, t))
        if bars[t][h] > lo_win * FM:
            continue
        # ④ 「涨一波」
        u = None
        for j in range(t + 1, min(t + 1 + RW, n_days)):
            if bars[j][h] >= bars[t][h] * RM:
                u = j
                break
        if u is None:
            continue
        gap_low_pre, gap_high_pre = bars[t - 1][h], bars[t][l]  # 缺口上下沿
        # ⑤ 「回调到缺口附近」（首次触及 = d0）
        d0 = None
        for j in range(u + 1, min(u + 1 + PW, n_days)):
            if bars[j][l] <= gap_high_pre * NG:
                d0 = j
                break
        if d0 is None:
            continue
        peak = max(bars[j][h] for j in range(t, u + 1))
        base_tor = bars[t][tor]

        def _feat(j: int) -> dict:
            pb = [bars[x][tor] for x in range(t + 1, j + 1)]
            pb_tor = statistics.fmean(pb) if pb else 0.0
            shrink = (pb_tor / base_tor) if base_tor > 0 else None
            return {
                "is_yang": bars[j][c] > bars[j][o],
                "prev_yin": bars[j - 1][c] < bars[j - 1][o],
                "engulfs": bars[j][c] >= bars[j - 1][o],
                "expand": (pb_tor > 0 and bars[j][tor] >= VE * pb_tor),
                "filled": bars[j][l] <= gap_low_pre,
                "shrink": shrink,
            }

        win = list(range(d0, min(d0 + BW, n_days)))
        sig_j, label = None, "无买点·仅回踩到缺口"
        for j in win:                                    # 优先：买点一
            f = _feat(j)
            if f["is_yang"] and f["prev_yin"] and f["engulfs"] and f["expand"]:
                sig_j, label = j, "买点一·阳盖阴放量"
                break
        if sig_j is None:
            for j in win:                                # 其次：阳盖阴但缩量
                f = _feat(j)
                if f["is_yang"] and f["prev_yin"] and f["engulfs"]:
                    sig_j, label = j, "阳盖阴但缩量"
                    break
        if sig_j is None:
            for j in win:                                # 最后：补缺口买阴
                f = _feat(j)
                if f["filled"] and bars[j][c] < bars[j][o]:
                    sig_j, label = j, "买点三·补缺口买阴"
                    break
        if sig_j is None:
            sig_j = d0                                   # 对照组：仅回踩到缺口
        f = _feat(sig_j)
        out.append({
            "code": code, "limit_idx": t, "peak_idx": u, "touch_idx": d0,
            "sig_idx": sig_j, "lag_days": sig_j - d0,
            # ★ 缺口上下沿的**绝对价**（分钟线脚本要用它算「破位深度」，纪律 10：派生口径同源）
            "gap_low": round(gap_low_pre, 4), "gap_high": round(gap_high_pre, 4),
            "limit_day_idx": bars[t][0], "touch_day_idx": bars[d0][0],
            "gap_pct": round((gap_high_pre / gap_low_pre - 1) * 100, 2),
            "pullback_pct": round((bars[sig_j][c] / peak - 1) * 100, 2),
            "shrink": round(f["shrink"], 3) if f["shrink"] is not None else None,
            "filled": bool(f["filled"]),
            "label": label,
            "amount_k": round(bars[sig_j][amt], 1),
        })
    return out


# ─────────────────────────── 统计 ───────────────────────────

def _fwd(bars: list[tuple], d: int, h: int):
    if d + h >= len(bars):
        return None
    return bars[d + h][4] / bars[d][4] - 1.0


def _agg(vals: list[float], excess: list[float]) -> dict:
    if not vals:
        return {"n": 0}
    s = sorted(vals)
    n = len(s)
    med = s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2
    return {
        "n": n,
        "mean_pct": round(statistics.fmean(vals) * 100, 2),
        "median_pct": round(med * 100, 2),
        "win_pct": round(100.0 * sum(1 for v in vals if v > 0) / n, 1),
        "excess_mean_pct": round(statistics.fmean(excess) * 100, 2) if excess else None,
        "excess_median_pct": round(statistics.median(excess) * 100, 2) if excess else None,
        "excess_win_pct": (round(100.0 * sum(1 for v in excess if v > 0) / len(excess), 1)
                           if excess else None),
    }


def run(start: str, end: str, P: dict) -> tuple[dict, list[dict]]:
    """返回 `(研究汇总, 逐笔信号清单)`。清单供分钟线脚本消费（带同源缺口上下沿）。"""
    mx = _find_cache("marketx", start, end)
    lm = _find_cache("limits", start, end)
    print(f"[queqiao] marketx = {mx.name}")
    print(f"[queqiao] limits  = {lm.name}")
    market = load_market(mx)
    limits = load_market(lm)
    days, didx, series = build_series(market)
    bench = build_bench(days, market, sorted(series.keys()), P)
    n_days = len(days)

    # 涨停日索引（**全局**日索引）→ 之后按每只票自己的位置重新映射
    lim_days: dict[str, set[int]] = defaultdict(set)
    for d, codes in limits.items():
        i = didx.get(d)
        if i is None:
            continue
        for c in codes:
            lim_days[str(c)].add(i)

    all_sig: list[dict] = []
    n_limit_days = 0
    n_gap_limit = 0
    for code, bars in series.items():
        ld = lim_days.get(code)
        if not ld:
            continue
        # ★ 全局日索引 → 该票 series 内的位置（停牌日不占位，必须显式映射）
        pos_of = {b[0]: k for k, b in enumerate(bars)}
        li = {pos_of[i] for i in ld if i in pos_of}
        if not li:
            continue
        n_limit_days += len(li)
        for t in li:
            if t >= 1 and bars[t][3] > bars[t - 1][2]:
                n_gap_limit += 1
        for s in detect_code(code, bars, li, len(bars), P):
            b = bars[s["sig_idx"]]
            if b[7] < P["min_amount_k"]:      # 流动性硬门槛
                continue
            s["day_idx"] = b[0]
            s["date"] = days[b[0]]
            s["year"] = s["date"][:4]
            all_sig.append(s)
    print(f"[queqiao] 涨停日 {n_limit_days} 个 · 其中留跳空缺口 {n_gap_limit} 个 "
          f"· 命中鹊桥相会 {len(all_sig)} 个")

    # 前瞻收益 + 超额
    by_label: dict[str, dict] = {}
    for s in all_sig:
        bars = series[s["code"]]
        d = s["sig_idx"]                      # series 内位置
        gi = s["day_idx"]                     # 全局日索引（用于基准对齐）
        s["fwd"] = {}
        for h in P["horizons"]:
            r = _fwd(bars, d, h)
            if r is None:
                continue
            bm, bmed = bench.get(h, (None, None))
            mv = float(bm[gi]) if bm is not None and gi < len(bm) and np.isfinite(bm[gi]) else None
            dv = (float(bmed[gi]) if bmed is not None and gi < len(bmed)
                  and np.isfinite(bmed[gi]) else None)
            # ★ 主口径：与**截面中位数**比（统计量对统计量）；mean 版仅作旁证
            s["fwd"][str(h)] = {"ret": r,
                                "excess": (r - dv) if dv is not None else None,
                                "excess_vs_mean": (r - mv) if mv is not None else None}

    def _collect(items, h):
        vals, exc = [], []
        for s in items:
            f = s["fwd"].get(str(h))
            if not f:
                continue
            vals.append(f["ret"])
            if f["excess"] is not None:
                exc.append(f["excess"])
        return vals, exc

    for s in all_sig:
        g = by_label.setdefault(s["label"], [])
        g.append(s)

    groups = {}
    for label, items in sorted(by_label.items()):
        groups[label] = {h: _agg(*_collect(items, h)) for h in P["horizons"]}
    groups["【全样本】"] = {h: _agg(*_collect(all_sig, h)) for h in P["horizons"]}

    # 条件分组（检验教材的具体断言）
    def _bucket(pred, name):
        items = [s for s in all_sig if pred(s)]
        return name, items

    conds = [
        _bucket(lambda s: s["shrink"] is not None and s["shrink"] <= P["shrink_max"],
                "缩量回踩（教材说=桥）"),
        _bucket(lambda s: s["shrink"] is not None and s["shrink"] > P["shrink_max"],
                "放量回踩（教材说=坑）"),
        _bucket(lambda s: not s["filled"], "未回补缺口"),
        _bucket(lambda s: s["filled"], "已回补缺口"),
        _bucket(lambda s: s["gap_pct"] >= 2.0, "跳空 ≥2%"),
        _bucket(lambda s: s["gap_pct"] < 2.0, "跳空 <2%"),
    ]
    cond_groups = {name: {h: _agg(*_collect(items, h)) for h in P["horizons"]}
                   for name, items in conds}

    # 分年稳健性（只看主买点组 + 全样本）
    by_year = {}
    for y in sorted({s["year"] for s in all_sig}):
        sub = [s for s in all_sig if s["year"] == y]
        main = [s for s in sub if s["label"] == "买点一·阳盖阴放量"]
        bench_y = [s for s in sub if s["label"] == "无买点·仅回踩到缺口"]
        by_year[y] = {
            "n": len(sub),
            "all": {h: _agg(*_collect(sub, h)) for h in P["horizons"]},
            "main": {h: _agg(*_collect(main, h)) for h in P["horizons"]},
            "ctrl": {h: _agg(*_collect(bench_y, h)) for h in P["horizons"]},
        }

    # ★ 「缩量回踩是桥 / 放量回踩是坑」是唯一被主表支持的断言 ⇒ 必须单独过分年。
    #   不过这一关，它就只是一年的巧合（本项目已多次栽在"只在某一年成立"上）。
    SM = P["shrink_max"]

    def _shrink_grp(items, lo, hi):
        return [s for s in items if s["shrink"] is not None and lo <= s["shrink"] < hi]

    cond_year = {}
    for y in sorted({s["year"] for s in all_sig}):
        sub = [s for s in all_sig if s["year"] == y]
        cond_year[y] = {
            "n": len(sub),
            "缩量回踩": {h: _agg(*_collect(_shrink_grp(sub, 0.0, SM), h))
                      for h in P["horizons"]},
            "放量回踩": {h: _agg(*_collect(_shrink_grp(sub, SM, 9e9), h))
                      for h in P["horizons"]},
        }

    # 案例体检：教材点名的 4 只，当前是否命中
    cases = []
    for code, name in CASE_CODES.items():
        bars = series.get(code)
        if not bars:
            cases.append({"code": code, "name": name, "status": "缓存中无此票"})
            continue
        # 只看最近 60 个交易日内是否出过信号
        recent = [s for s in all_sig if s["code"] == code and s["day_idx"] >= n_days - 60]
        last = bars[-1]
        ma20 = (statistics.fmean([b[4] for b in bars[-20:]]) if len(bars) >= 20 else None)
        cases.append({
            "code": code, "name": name, "status": "命中" if recent else "近期未命中",
            "last_date": days[int(last[0])], "last_close": round(last[4], 2),
            "above_ma20": (last[4] > ma20) if ma20 else None,
            "n_signals_in_window": len([s for s in all_sig if s["code"] == code]),
            "signals": [{k: s[k] for k in ("date", "label", "gap_pct", "pullback_pct",
                                           "shrink", "filled")} for s in recent],
        })

    counts = {
        "n_codes": len(series),
        "n_days": n_days,
        "n_limit_days": n_limit_days,
        "n_gap_limit_days": n_gap_limit,
        "n_signals": len(all_sig),
        "by_year": dict(Counter(s["year"] for s in all_sig)),
        "by_label": dict(Counter(s["label"] for s in all_sig)),
    }
    # 基准自身的水平（透明化：读者要能看到"超额"是相对什么算的）
    benchmark = {}
    for h in P["horizons"]:
        bm, bmed = bench.get(h, (None, None))
        if bm is None:
            continue
        benchmark[str(h)] = {
            "mean_pct": round(float(np.nanmean(bm)) * 100, 2) if np.isfinite(bm).any() else None,
            "median_pct": (round(float(np.nanmedian(bmed)) * 100, 2)
                           if np.isfinite(bmed).any() else None),
            "note": "窗口内逐日「全市场成交额达标票」的前瞻收益截面均值/中位数，再对日取平均",
        }
    return {
        "schema": 1,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "window": {"start": days[0], "end": days[-1], "days": n_days},
        "cache": {"marketx": mx.name, "limits": lm.name},
        "params": P,
        "counts": counts,
        "benchmark": benchmark,
        "groups": groups,
        "cond_groups": cond_groups,
        "by_year": by_year,
        "cond_by_year": cond_year,
        "case_study": cases,
    }, all_sig


# ─────────────────────────── 展示 ───────────────────────────

def _p(v):
    return "—" if v is None else f"{v:+.2f}%"


def _pick(g: dict, h: int) -> dict:
    """JSON 序列化会把 int 键变 str —— 两边都要能取到（否则整列显示「—」）。"""
    return g.get(h) or g.get(str(h)) or {}


def print_report(d: dict) -> None:
    P, C = d["params"], d["counts"]
    print("=" * 84)
    print(f"鹊桥相会实证  {d['window']['start']}~{d['window']['end']}"
          f"（{d['window']['days']} 交易日 / {C['n_codes']} 只）")
    print("=" * 84)
    print(f"漏斗：涨停日 {C['n_limit_days']} → 留跳空缺口 {C['n_gap_limit_days']}"
          f" → **完整命中鹊桥相会 {C['n_signals']}**")
    print(f"按年：{C['by_year']}")
    print(f"按买点：{C['by_label']}")
    bm = d.get("benchmark") or {}
    print("基准（全市场成交额达标票的前瞻收益，逐日截面后取平均）：")
    for h in P["horizons"]:
        b = bm.get(str(h)) or {}
        print(f"   {h:>3}日  均值 {_p(b.get('mean_pct'))}  中位 {_p(b.get('median_pct'))}")
    hs = P["horizons"]

    def _row(name, g):
        cells = "  ".join(
            f"{h}日 {_p(_pick(g, h).get('median_pct'))}"
            f"(超额 {_p(_pick(g, h).get('excess_median_pct'))})" for h in hs[:3])
        print(f"  {name:<22} n={_pick(g, hs[0]).get('n', 0):<6} {cells}")

    print("-" * 84)
    print("【买点分组】中位收益 / 中位超额（超额 = 相对全市场截面中位数）")
    for k, g in d["groups"].items():
        _row(k, g)
    print("-" * 84)
    print("【条件分组】")
    for k, g in d["cond_groups"].items():
        _row(k, g)
    print("-" * 84)
    print("【分年稳健性】全样本 / 主买点 / 对照（20 日）")
    for y, v in d["by_year"].items():
        print(f"  {y}  n={v['n']:<5} "
              f"全样本 {_p(_pick(v['all'], 20).get('median_pct'))}"
              f" | 买点一 {_p(_pick(v['main'], 20).get('median_pct'))}"
              f" | 对照组 {_p(_pick(v['ctrl'], 20).get('median_pct'))}")
    print("-" * 84)
    print("【缩量 vs 放量·分年】（20 日：中位收益 / 超额中位）")
    for y, v in (d.get("cond_by_year") or {}).items():
        s = _pick(v["缩量回踩"], 20)
        f = _pick(v["放量回踩"], 20)
        print(f"  {y}  缩量 n={s.get('n', 0):<4} {_p(s.get('median_pct'))}"
              f"(超额 {_p(s.get('excess_median_pct'))})"
              f" | 放量 n={f.get('n', 0):<4} {_p(f.get('median_pct'))}"
              f"(超额 {_p(f.get('excess_median_pct'))})")
    print("=" * 84)


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="鹊桥相会战法实证检验")
    # --start 是**研究窗口起点**（固定回测参数，已在 selftest 豁免清单登记）；
    # --end 缺省动态解析，绝不硬编码（纪律 13）。
    ap.add_argument("--start", default="20240102")
    ap.add_argument("--end", default=None, help="YYYYMMDD；不传取本地缓存窗口的最晚末日")
    ap.add_argument("--out", default=str(OUT_FILE))
    args = ap.parse_args()
    end = args.end or _latest_cached_end()
    d, signals = run(args.start, end, PARAMS)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    print_report(d)
    print(f"[queqiao] → {out}")

    # ★ 逐笔信号清单（供 scripts/backtest_queqiao_intraday.py 做分钟级检验）。
    #   带 params 指纹 ⇒ 下游命中时可比对"口径是否还是同一套"，不只看文件在不在。
    keys = ("code", "date", "year", "label", "day_idx", "limit_day_idx", "touch_day_idx",
            "lag_days", "gap_low", "gap_high", "gap_pct", "pullback_pct", "shrink",
            "filled", "amount_k", "fwd")
    sig_doc = {
        "schema": 1,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "window": d["window"],
        "params_sha1": params_fingerprint(PARAMS),
        "params": PARAMS,
        "n": len(signals),
        "signals": [{k: s.get(k) for k in keys} for s in signals],
    }
    Path(OUT_SIGNALS).write_text(json.dumps(sig_doc, ensure_ascii=False, indent=1),
                                 encoding="utf-8")
    print(f"[queqiao] → {OUT_SIGNALS}（{len(signals)} 例 · 指纹 "
          f"{sig_doc['params_sha1'][:12]}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
