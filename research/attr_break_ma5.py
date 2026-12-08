#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""买入前归因：哪些特征能在「买之前」就把会被 MA5 砍掉的票分出来。

背景
----
P01 档 156 笔平仓里，`stock_break_ma5`（收盘跌破 MA5）参与的 43 笔：
均值 −3.91%、**胜率 11.6%**、其余 113 笔均值 +6.86%、胜率 62.8%。
胜率 11.6% 说明这不是"止损设错"，而是这些票**买入那一刻就已注定要亏**。

本脚本只做一件事：用**信号日收盘即可获得**的信息（无任何未来函数），
逐个特征检查能不能把这 43 笔与其余 113 笔分开。

口径（必须写清，否则结论会被误用）
----------------------------------
- 坏组 = `stock_break_ma5 ∈ exit_rules`（宽口径 43 笔）。理由是"破 MA5 参与了卖出决定"。
  纯口径（exit_rules 恰为 ['stock_break_ma5']，23 笔）作为稳健性对照一并输出。
- 特征全部取**信号日 d**（= 买入日前一交易日）收盘值；不使用 d 之后的任何数据。
- 区分度用单变量 AUC（Mann-Whitney U 归一化）。AUC 无方向，另给"坏组均值 vs 好组均值"定向。
  样本仅 43 vs 113，**AUC 在 0.65 以下一律视为不可分辨**。
- 「过滤后效果」是**笔级近似**（把某些买入直接划掉，再看剩余笔的均值/胜率），
  **不是真回测**：真过滤会改变资金流与复利路径，必须重跑内核才算数。此处只用于筛选候选因子。

输出
----
- reports/attr_break_ma5.json   全量结果
- 控制台摘要
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

BASE = ROOT / "reports" / "v7_base_latest.json"
OUT = ROOT / "reports" / "attr_break_ma5.json"
CACHE_DIR = ROOT / "data" / "backtest" / "cache"

BAD_RULE = "stock_break_ma5"


# ---------------------------------------------------------------- 数据装配


def load_cache_path() -> Path:
    """基准 meta 里记着它用的缓存文件，优先按那个读（避免与其它缓存混用）。"""
    meta = json.loads(BASE.read_text(encoding="utf-8")).get("meta") or {}
    p = meta.get("cache")
    if p and Path(p).exists():
        return Path(p)
    cands = sorted(CACHE_DIR.glob("marketx_*.pkl"))
    if not cands:
        raise FileNotFoundError(f"{CACHE_DIR} 下没有 marketx_*.pkl")
    return cands[-1]


def build_panel(cache: dict, codes: set[str]) -> dict[str, pd.DataFrame]:
    """把 dict[date][code]->bar 转成按 code 为列的多个面板。"""
    dates = sorted(cache)
    fields = ("close", "high", "amount", "pct_chg", "turnover_rate", "open")
    cols: dict[str, dict[str, list[float]]] = {f: {c: [] for c in codes} for f in fields}
    for d in dates:
        day = cache[d]
        for c in codes:
            bar = day.get(c)
            for f in fields:
                cols[f][c].append(np.nan if not bar else bar.get(f, np.nan))
    idx = pd.Index(dates, name="date")
    return {f: pd.DataFrame(cols[f], index=idx) for f in fields}


# ---------------------------------------------------------------- 特征


def load_sector_panel() -> dict[str, pd.Series]:
    """行业 ETF 收盘序列（sector 名 -> Series[date]）。数据缺的行业直接不进来。"""
    path = ROOT / "data" / "etf" / "industry_etf.pkl"
    if not path.exists():
        return {}
    import pickle

    raw = pickle.loads(path.read_bytes())
    out: dict[str, pd.Series] = {}
    for name, v in raw.items():
        try:
            s = pd.Series(v["close"], index=[str(x) for x in v["dates"]], dtype=float)
        except (KeyError, TypeError, ValueError):
            continue
        s = s[~s.index.duplicated(keep="last")].sort_index()
        if len(s) > 100:
            out[name] = s
    return out


def sector_feats(sec: pd.Series | None, sig_date: str) -> dict:
    """板块在信号日收盘的状态。缺失一律 NaN，不做插补。"""
    nan = {"sec_pct": np.nan, "sec_dist_ma7": np.nan, "sec_ret5": np.nan,
           "sec_dist_ma20": np.nan, "sec_ma10_30_60": np.nan, "sec_bull": np.nan}
    if sec is None or sig_date not in sec.index:
        return nan
    i = sec.index.get_loc(sig_date)
    if i < 65:
        return nan
    s = sec.iloc[: i + 1]
    px = s.iloc[-1]
    ma7, ma10, ma30, ma60 = (s.rolling(w).mean().iloc[-1] for w in (7, 10, 30, 60))
    ma20 = s.rolling(20).mean().iloc[-1]
    if not all(np.isfinite([ma7, ma20, ma60])):
        return nan
    return {
        "sec_pct": float(px / s.iloc[-2] - 1) * 100,
        "sec_dist_ma7": float((px / ma7 - 1) * 100),
        "sec_ret5": float((px / s.iloc[-6] - 1) * 100),
        "sec_dist_ma20": float((px / ma20 - 1) * 100),
        "sec_ma10_30_60": float((ma10 / ma60 - 1) * 100),
        "sec_bull": float(1.0 if (ma10 > ma30 > ma60) else 0.0),
    }


def feats_for(px: dict[str, pd.DataFrame], code: str, d: str,
              sector: str | None = None, sec_panel: dict[str, pd.Series] | None = None) -> dict | None:
    """在**买入信号日**收盘计算特征。

    ★★ 未来函数警示（2026-12-08 第一版写错过一次）：
    `trades[].d` 是**买入成交日**（开盘成交），不是信号日。买入当天收盘价在决策时点不可得。
    信号日 = `d` 的前一交易日。所有特征一律用 pos-1 及之前的数据。
    自检：信号日涨幅必须 ≥6%（买点硬条件），若均值不达标说明日期又错位了。
    """
    close, high = px["close"], px["high"]
    amt, pct, turn = px["amount"], px["pct_chg"], px["turnover_rate"]

    if code not in close.columns or d not in close.index:
        return None
    pos = close.index.get_loc(d) - 1          # ← 信号日（买入成交日的前一交易日）
    if pos < 65:                              # MA60 + 缓冲，回看不足就不算
        return None
    sig_date = str(close.index[pos])

    c = close[code].iloc[: pos + 1]
    h = high[code].iloc[: pos + 1]
    a = amt[code].iloc[: pos + 1]
    p = pct[code].iloc[: pos + 1]
    t = turn[code].iloc[: pos + 1]

    px_now = c.iloc[-1]
    if not np.isfinite(px_now) or px_now <= 0:
        return None

    ma5, ma7, ma10 = c.rolling(5).mean().iloc[-1], c.rolling(7).mean().iloc[-1], c.rolling(10).mean().iloc[-1]
    ma20, ma60 = c.rolling(20).mean().iloc[-1], c.rolling(60).mean().iloc[-1]
    if not all(np.isfinite([ma5, ma7, ma20, ma60])):
        return None

    amt_prev5 = a.iloc[-6:-1].mean()
    ret5 = px_now / c.iloc[-6] - 1 if len(c) > 6 else np.nan
    ret20 = px_now / c.iloc[-21] - 1 if len(c) > 21 else np.nan
    # 连续在 MA5 上方的天数（趋势持续性）
    above = (c > c.rolling(5).mean()).astype(float)
    run = 0
    for v in above.iloc[::-1]:
        if v == 1:
            run += 1
        else:
            break
    # 距 60 日最高收盘
    hi60 = c.iloc[-60:].max()

    out = {
        "sig_date": sig_date,
        "pct_chg": float(p.iloc[-1]) if np.isfinite(p.iloc[-1]) else np.nan,
        # 缓存里 amount 的单位是**千元**（实测 1e6 千元 = 10 亿，与 MIN_AMT=1e8 元吻合）
        "amount_yi": float(a.iloc[-1]) / 1e5 if np.isfinite(a.iloc[-1]) else np.nan,
        "amt_mult": float(a.iloc[-1] / amt_prev5) if amt_prev5 and np.isfinite(amt_prev5) and amt_prev5 > 0 else np.nan,
        "turnover": float(t.iloc[-1]) if np.isfinite(t.iloc[-1]) else np.nan,
        "dist_ma5": float((px_now / ma5 - 1) * 100),
        "dist_ma7": float((px_now / ma7 - 1) * 100),
        "ma5_ma20": float((ma5 / ma20 - 1) * 100),
        "ma20_ma60": float((ma20 / ma60 - 1) * 100),
        "ret5": float(ret5 * 100) if np.isfinite(ret5) else np.nan,
        "ret20": float(ret20 * 100) if np.isfinite(ret20) else np.nan,
        "dist_hi60": float((px_now / hi60 - 1) * 100),
        "vol20": float(c.pct_change(fill_method=None).iloc[-20:].std() * 100),
        "ma5_run": float(run),
        "ma5_slope": float((c.rolling(5).mean().iloc[-1] / c.rolling(5).mean().iloc[-6] - 1) * 100)
        if len(c) > 6 else np.nan,
    }
    sec_series = (sec_panel or {}).get(sector) if sector else None
    out.update(sector_feats(sec_series, sig_date))
    return out


# ---------------------------------------------------------------- 统计


def auc_score(x: np.ndarray, y: np.ndarray) -> float:
    """单变量 AUC（Mann-Whitney U 归一化），y=1 为坏组。0.5=不可分辨。"""
    ok = np.isfinite(x)
    x, y = x[ok], y[ok]
    n1, n0 = int(y.sum()), int((1 - y).sum())
    if n1 < 3 or n0 < 3:
        return float("nan")
    order = x.argsort()
    ranks = np.empty(len(x), dtype=float)
    ranks[order] = np.arange(1, len(x) + 1)
    # 处理并列：同值取平均秩
    _, inv, cnt = np.unique(x, return_inverse=True, return_counts=True)
    if (cnt > 1).any():
        sums = np.zeros(len(cnt))
        np.add.at(sums, inv, ranks)
        ranks = (sums / cnt)[inv]
    u = ranks[y == 1].sum() - n1 * (n1 + 1) / 2
    return float(u / (n1 * n0))


def describe(vals: list[float]) -> dict:
    arr = np.array([v for v in vals if np.isfinite(v)])
    if arr.size == 0:
        return {"n": 0}
    return {
        "n": int(arr.size),
        "mean": float(arr.mean()),
        "median": float(np.median(arr)),
        "p25": float(np.percentile(arr, 25)),
        "p75": float(np.percentile(arr, 75)),
    }


def main() -> int:
    base = json.loads(BASE.read_text(encoding="utf-8"))
    trades = base["trades"]
    import pickle

    cache = pickle.loads(load_cache_path().read_bytes())
    codes = {t["c"] for t in trades}
    print(f"[data] 缓存 {load_cache_path().name}｜交易日 {len(cache)}｜涉及个股 {len(codes)}", flush=True)

    px = build_panel(cache, codes)
    sec_panel = load_sector_panel()
    hit = sum(1 for t in trades if t.get("sector") in sec_panel)
    print(f"[sector] 行业 ETF {len(sec_panel)} 个；能匹配到板块的样本 {hit}/{len(trades)} 笔"
          f"（未匹配的板块特征留空，不做插补）", flush=True)

    rows = []
    for t in trades:
        f = feats_for(px, t["c"], t["d"], t.get("sector"), sec_panel)
        if f is None:
            continue
        bad = BAD_RULE in (t.get("exit_rules") or [])
        rows.append({"code": t["c"], "d": t["d"], "ret": t["ret"], "bad": bad,
                     "sector": t.get("sector"), **f})

    df = pd.DataFrame(rows)
    n_bad = int(df["bad"].sum())
    print(f"[sample] 可用样本 {len(df)} 笔（坏组 {n_bad} / 好组 {len(df) - n_bad}）", flush=True)

    feats = [c for c in df.columns if c not in ("code", "d", "sig_date", "ret", "bad", "sector")]
    y = df["bad"].to_numpy(float)

    # ★ 日期错位自检：买点硬条件是信号日涨幅 >6%，若不成立说明特征日又取错了
    sig_pct_mean = float(df["pct_chg"].mean())
    print(f"[check] 信号日涨幅均值 {sig_pct_mean:+.2f}%（买点要求 >6%）；"
          f"若低于 6% 说明特征日错位，结论不可用", flush=True)
    if sig_pct_mean <= 6.0:
        print("[check] ✗ 信号日涨幅不达标 —— 中止，不输出结论", file=sys.stderr, flush=True)
        return 3

    table = []
    for f in feats:
        x = df[f].to_numpy(float)
        a = auc_score(x, y)
        bad_v = df.loc[df["bad"], f]
        good_v = df.loc[~df["bad"], f]
        table.append({
            "feature": f,
            "auc": a,
            "sep": max(a, 1 - a) if np.isfinite(a) else float("nan"),
            "bad_mean": float(bad_v.mean()), "bad_median": float(bad_v.median()),
            "good_mean": float(good_v.mean()), "good_median": float(good_v.median()),
            "dir": "越大越坏" if np.isfinite(a) and a > 0.5 else "越小越坏",
        })
    table.sort(key=lambda r: -(r["sep"] if np.isfinite(r["sep"]) else 0))

    print("\n== 单变量区分度（sep = max(AUC,1-AUC)，<0.65 视为不可分辨） ==", flush=True)
    print(f"{'特征':<14}{'AUC':>7}{'sep':>7}{'坏组均值':>10}{'好组均值':>10}  方向", flush=True)
    for r in table:
        flag = "" if r["sep"] >= 0.65 else "  (不可分辨)"
        print(f"{r['feature']:<14}{r['auc']:>7.3f}{r['sep']:>7.3f}"
              f"{r['bad_mean']:>10.2f}{r['good_mean']:>10.2f}  {r['dir']}{flag}", flush=True)

    # ---- 分箱：对 sep>=0.6 的特征，看 5 分位箱里坏组占比是否单调
    bins_out = {}
    for r in table:
        if not (np.isfinite(r["sep"]) and r["sep"] >= 0.60):
            continue
        f = r["feature"]
        x = df[f]
        if x.notna().sum() < 40:
            continue
        try:
            q = pd.qcut(x, 5, duplicates="drop")
        except ValueError:
            continue
        g = df.groupby(q, observed=True).agg(n=("bad", "size"), bad=("bad", "sum"), ret=("ret", "mean"))
        g["bad_rate"] = (g["bad"] / g["n"] * 100).round(1)
        bins_out[f] = [
            {"bin": str(k), "n": int(v["n"]), "bad_rate": float(v["bad_rate"]),
             "ret_mean": round(float(v["ret"]), 2)}
            for k, v in g.iterrows()
        ]

    print("\n== 分箱（坏组占比 / 该箱平均收益） ==", flush=True)
    for f, bs in bins_out.items():
        seg = " | ".join(f"{b['bad_rate']:>4.0f}%/{b['ret_mean']:+.1f}%(n{b['n']})" for b in bs)
        print(f"{f:<14} {seg}", flush=True)

    # ---- 单因子近似过滤（笔级，非真回测）
    filt_out = []
    for r in table:
        if not (np.isfinite(r["sep"]) and r["sep"] >= 0.65):
            continue
        f = r["feature"]
        x = df[f]
        # 两个方向都试，取"剔除后均值提升最多且剔除笔数<=40%"的那个阈值
        for sign in (1, -1):
            xs = x * sign
            for thr in np.nanpercentile(xs, np.arange(10, 91, 5)):
                keep = df[xs > thr]
                if len(keep) < len(df) * 0.6 or len(keep) == len(df):
                    continue
                dropped = len(df) - len(keep)
                filt_out.append({
                    "feature": f, "sign": sign, "thr": float(thr),
                    "dropped": dropped,
                    "keep_mean": float(keep["ret"].mean()),
                    "keep_win": float((keep["ret"] > 0).mean() * 100),
                    "keep_bad": int(keep["bad"].sum()),
                })
    filt_out.sort(key=lambda r: -r["keep_mean"])
    print("\n== 单因子近似过滤（笔级近似，非真回测；按剩余笔均值排序 top6） ==", flush=True)
    for r in filt_out[:6]:
        cond = f"{r['feature']} {'>' if r['sign'] == 1 else '<'} {r['thr']:.2f}"
        print(f"  {cond:<26} 剔除 {r['dropped']:>2} 笔 → 剩余 {len(df) - r['dropped']:>3} 笔 "
              f"均值 {r['keep_mean']:+.2f}% 胜率 {r['keep_win']:.1f}% 坏组残留 {r['keep_bad']}", flush=True)

    # ---- 双因子交叉：突破幅度 × 放量倍数（最锋利的两个单因子放在一起看）
    cross = {}
    if df["dist_ma7"].notna().sum() > 60 and df["amt_mult"].notna().sum() > 60:
        d3 = pd.qcut(df["dist_ma7"], 3, labels=["贴线", "中等", "远离"], duplicates="drop")
        a3 = pd.qcut(df["amt_mult"], 3, labels=["量弱", "量中", "量强"], duplicates="drop")
        g = df.groupby([d3, a3], observed=True).agg(
            n=("bad", "size"), bad=("bad", "sum"), ret=("ret", "mean"))
        g["bad_rate"] = (g["bad"] / g["n"] * 100).round(1)
        cross = {f"{i}｜{j}": {"n": int(v["n"]), "bad_rate": float(v["bad_rate"]),
                              "ret_mean": round(float(v["ret"]), 2)}
                 for (i, j), v in g.iterrows()}
        print("\n== 交叉：突破幅度（行）× 放量倍数（列） ==", flush=True)
        for k, v in sorted(cross.items(), key=lambda kv: -kv[1]["bad_rate"]):
            print(f"  {k:<12} n={v['n']:>3} 坏组 {v['bad_rate']:>5.1f}% 均值 {v['ret_mean']:+.2f}%",
                  flush=True)

    # ---- 交叉：个股贴线 × 板块过热（两个方向性最强的因子组合）
    cross2 = {}
    if df["sec_pct"].notna().sum() >= 60 and df["dist_ma7"].notna().sum() >= 60:
        sub = df[df["sec_pct"].notna() & df["dist_ma7"].notna()].copy()
        sub["个股"] = np.where(sub["dist_ma7"] >= 4.0, "远离MA7", "贴线MA7")
        sub["板块"] = np.where(sub["sec_pct"] >= 3.0, "板块热(≥3%)", "板块温(<3%)")
        g2 = sub.groupby(["板块", "个股"], observed=True).agg(
            n=("bad", "size"), bad=("bad", "sum"), ret=("ret", "mean"))
        g2["bad_rate"] = (g2["bad"] / g2["n"] * 100).round(1)
        cross2 = {f"{i}｜{j}": {"n": int(v["n"]), "bad_rate": float(v["bad_rate"]),
                               "ret_mean": round(float(v["ret"]), 2)}
                  for (i, j), v in g2.iterrows()}
        print("\n== 交叉：板块温度（行）× 个股贴线（列），仅板块可匹配样本 ==", flush=True)
        for k, v in sorted(cross2.items(), key=lambda kv: -kv[1]["bad_rate"]):
            print(f"  {k:<26} n={v['n']:>3} 坏组 {v['bad_rate']:>5.1f}% 均值 {v['ret_mean']:+.2f}%",
                  flush=True)
        # 关键格：个股贴线 MA7（不论板块冷热）—— 两格坏组率都是 50%，均值≈0
        line = sub["个股"] == "贴线MA7"
        k = sub[~line]
        base_mean, base_win = sub["ret"].mean(), (sub["ret"] > 0).mean() * 100
        keep_mean, keep_win = k["ret"].mean(), (k["ret"] > 0).mean() * 100
        print(f"  → 剔除「贴线MA7」{int(line.sum())} 笔后：保留 {len(k)} 笔 均值 {keep_mean:+.2f}% "
              f"胜率 {keep_win:.1f}% 坏组 {int(k['bad'].sum())}（原 {len(sub)} 笔 / "
              f"{base_mean:+.2f}% / {base_win:.1f}% / 坏组 {int(sub['bad'].sum())}）", flush=True)
        cross2["_drop_line"] = {
            "n_drop": int(line.sum()), "n_keep": int(len(k)),
            "mean_before": round(float(base_mean), 2), "mean_after": round(float(keep_mean), 2),
            "win_before": round(float(base_win), 1), "win_after": round(float(keep_win), 1),
            "bad_before": int(sub["bad"].sum()), "bad_after": int(k["bad"].sum()),
        }

    # ---- 可落地的候选规则（一律笔级近似，真效果须重跑内核）
    rules = {
        "A 突破幅度(MA7) ≥ 4%": df["dist_ma7"] >= 4.0,
        "B 幅度≥4% 且 放量≥1.5倍": (df["dist_ma7"] >= 4.0) & (df["amt_mult"] >= 1.5),
        "C 幅度≥3% 且 信号日涨幅≥7%": (df["dist_ma7"] >= 3.0) & (df["pct_chg"] >= 7.0),
        "D 距 MA5 ≥ 4%": df["dist_ma5"] >= 4.0,
        "E 幅度≥4% 且 距MA5≥4%": (df["dist_ma7"] >= 4.0) & (df["dist_ma5"] >= 4.0),
    }
    rule_out = {}
    print("\n== 候选规则（笔级近似，非真回测；原基准 155 笔均值 "
          f"{df['ret'].mean():+.2f}% / 胜率 {(df['ret'] > 0).mean() * 100:.1f}%） ==", flush=True)
    for name, m in rules.items():
        k = df[m]
        if len(k) < 20:
            continue
        rule_out[name] = {
            "n_keep": int(len(k)), "n_drop": int(len(df) - len(k)),
            "mean": round(float(k["ret"].mean()), 2),
            "win": round(float((k["ret"] > 0).mean() * 100), 1),
            "bad_left": int(k["bad"].sum()),
            "worst": round(float(k["ret"].min()), 2),
        }
        v = rule_out[name]
        print(f"  {name:<30} 保留 {v['n_keep']:>3} 笔（剔 {v['n_drop']:>2}）均值 {v['mean']:+.2f}% "
              f"胜率 {v['win']:.1f}% 坏组残留 {v['bad_left']:>2} 最差 {v['worst']:+.2f}%", flush=True)

    # ---- 纯口径稳健性
    pure = [t for t in trades if (t.get("exit_rules") or []) == [BAD_RULE]]
    pure_codes = {(t["c"], t["d"]) for t in pure}
    df["pure"] = [bool((r.code, r.d) in pure_codes) for r in df.itertuples()]
    y2 = df["pure"].to_numpy(float)
    pure_auc = {f: auc_score(df[f].to_numpy(float), y2) for f in feats}

    out = {
        "meta": {
            "base": str(BASE.relative_to(ROOT)),
            "cache": load_cache_path().name,
            "bad_rule": BAD_RULE,
            "bad_def": "exit_rules 含 stock_break_ma5（宽口径）",
            "n_total": len(trades), "n_used": len(df), "n_bad": n_bad,
            "n_pure": len(pure),
            "note": "特征全部取信号日收盘；过滤效果为笔级近似，非真回测",
        },
        "baseline": {
            "all_mean": float(df["ret"].mean()),
            "bad_mean": float(df.loc[df["bad"], "ret"].mean()),
            "good_mean": float(df.loc[~df["bad"], "ret"].mean()),
            "bad_win": float((df.loc[df["bad"], "ret"] > 0).mean() * 100),
            "good_win": float((df.loc[~df["bad"], "ret"] > 0).mean() * 100),
        },
        "features": table,
        "bins": bins_out,
        "filters_top": filt_out[:12],
        "cross": cross,
        "cross_sector": cross2,
        "rules": rule_out,
        "pure_auc": {k: (None if not np.isfinite(v) else round(v, 4)) for k, v in pure_auc.items()},
        "rows": rows,
    }
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n[out] {OUT.relative_to(ROOT)}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
