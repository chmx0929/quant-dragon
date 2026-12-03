# -*- coding: utf-8 -*-
"""每日 1 只 · T+3 相对上证超额：规则 c_all3 vs Ridge vs LightGBM，滚动样本外。

标签 = 个股 T+1 开盘至 T+3 开盘**公司行动桥接后**收益 − 上证同期收益。
特征只来自 T 日及以前；训练/测试按时间顺序，折边界默认 purge 3 日。
最终选择交给同一 short_horizon.simulate，包含真实费率与可交易性。

★ 因子构建（2026-11-12 重构）
- 因子集合与分组：`quant/factors/spec.py`（本文件只再导出 `FEATURES_*`）；
- 量价公式：`quant/factors/price.py`（纯函数，有单元测试）；
- 横截面聚合：`quant/factors/context.py`；
- 有效性评估：`quant/factors/evaluate.py` + `scripts/factor_ic.py`。
本文件只负责「加载面板 → 编排取数 → 训练/回测」，不再内联因子公式。

用法：python scripts/excess_model.py
"""
from __future__ import annotations

import argparse
import bisect
import json
import math
import statistics
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import scripts.backtest_plan_portfolio as B
from config.strategy import EXEC_EXIT_MODE, EXEC_STOP_PCT, MAX_MOM20_PCT, RANGE_SKIP_BUY
from quant.backtest.short_horizon import ShortConfig, simulate
from quant.backtest.total_return import open_to_open_tr
from quant.factors import (FEATURES_EXT, FEATURES_FLOW, FEATURES_FULL,
                           FEATURES_PROD, FEATURES_SEL, FEATURES_SEL3,
                           FEATURES_V2, ensure_consistent)
from quant.factors import FEATURES_CANDIDATES  # noqa: F401  # 再导出
from quant.factors import FEATURES_RESEARCH  # noqa: F401  # 再导出，factor_ic 使用
from quant.factors import FACTOR_GROUPS  # noqa: F401  # 再导出，供 EM.FACTOR_GROUPS
from quant.factors import altdata as ALT
from quant.factors import context as CF
from quant.factors import price as PF
from scripts.short_optimize import _c_all3

# ★ 因子集合与分组已迁到 `quant/factors/spec.py`（2026-11-12）：
#   这里是**再导出**，保持 `EM.FEATURES_V2` / `EM.FACTOR_GROUPS` 等历史引用可用。
#   新增因子请改注册表，不要在本文件追加列表 —— 手写列表与分组字典曾各写一份，
#   结果 `net_inflow_5d` 进了 V2 却漏出分组。
FEATURES = FEATURES_FULL


def _safe(v, default=0.0):
    try:
        x = float(v)
        return x if math.isfinite(x) else default
    except (TypeError, ValueError):
        return default


def _num(v):
    """缺失保留 NaN（扩展因子用；0 与「无数据」语义不同）。"""
    try:
        x = float(v)
        return x if math.isfinite(x) else float("nan")
    except (TypeError, ValueError):
        return float("nan")


def load_ext_aux(with_alt: bool = False) -> dict:
    """加载扩展因子所需面板；文件缺失时抛错，不静默降级。

    with_alt=True 时额外加载候选因子面板（技术/财务质量/分析师/筹码/两融/预告），
    缺文件只让该组整列 NaN，不阻断现有特征。

    ★ 资金流文件名带日期区间（`flow_<start>-<end>.pkl`），硬编码某个日期会在
      下次补数后立刻失效（本项目已发生过）。这里取「结束日最新、同起始日最早」
      的面板，并把实际文件名打到 stderr，保证结果可复现、可追责。
    """
    import pickle
    import re
    pe = pickle.loads((B.CACHE_DIR / "pe_panel.pkl").read_bytes())
    # 选「结束日最新、同结束日下起始日最早」的面板：只按文件名字典序会挑到
    # 起始更晚（历史更短）的增量文件，回测区间被悄悄截短。
    cands = []
    for p in (ROOT / "data" / "alt").glob("flow_*.pkl"):
        m = re.fullmatch(r"flow_(\d{8})-(\d{8})\.pkl", p.name)
        if m:
            cands.append((m.group(2), m.group(1), p))
    if not cands:
        raise FileNotFoundError(
            "缺资金流面板：data/alt/flow_<start>-<end>.pkl（先跑 scripts/fetch_alt_flow.py）")
    latest_end = max(c[0] for c in cands)
    flow_path = min((c for c in cands if c[0] == latest_end), key=lambda c: c[1])[2]
    print(f"[ext] 资金流面板：{flow_path.name}", file=sys.stderr)
    flow = pickle.loads(flow_path.read_bytes())
    fin = pickle.loads((B.CACHE_DIR / "fin_panel.pkl").read_bytes())
    meta = pickle.loads((B.CACHE_DIR / "pit_stock_meta.pkl").read_bytes())
    out = {
        "pe": pe,
        "pe_date": {str(d): i for i, d in enumerate(pe["dates"])},
        "pe_code": {str(c): i for i, c in enumerate(pe["codes"])},
        "flow": flow,
        "fin": fin,
        "fin_dates": {c: [str(x[0]) for x in v] for c, v in fin.items()},
        "ind": {c: (v or {}).get("industry") for c, v in (meta.get("stocks") or {}).items()},
    }
    if with_alt:
        out["alt"] = ALT.load_panels(ROOT)
    return out


def _ridge_pipeline(ext: bool = False):
    """扩展特征含 NaN，需先按训练折中位数填补；基础特征保持原口径不变。"""
    from sklearn.impute import SimpleImputer
    from sklearn.linear_model import Ridge
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    if ext:
        return make_pipeline(SimpleImputer(strategy="median"), StandardScaler(),
                             Ridge(alpha=100.0))
    return make_pipeline(StandardScaler(), Ridge(alpha=100.0))


_MF_CACHE: dict | None = None


def _mf_panel() -> dict:
    """加载 moneyflow 面板 → {(ts_code, date): 5 日累计净流入(万元)}。

    ★ 2026-11-12：Ridge 之前只吃量价，看不到「谁在卖」；
      `net_inflow_5d` 补上主力资金方向（实测赛伍技术量价第一但主力净流出 6410 万）。
    ★ 路径必须相对 `ROOT` 解析：曾写成 `Path("data/backtest/cache")`，
      从其他工作目录启动时静默读不到面板，特征整列退化为 0。
    """
    global _MF_CACHE
    if _MF_CACHE is not None:
        return _MF_CACHE
    _MF_CACHE = {}
    try:
        import pandas as pd
        fs = sorted((ROOT / "data" / "backtest" / "cache").glob("moneyflow_*.pkl"))
        if not fs:
            return _MF_CACHE
        df = pd.read_pickle(fs[-1])
        df = df.sort_values(["ts_code", "trade_date"])
        df["net_5d"] = (df.groupby("ts_code")["net_mf_amount"]
                        .transform(lambda s: s.rolling(5, min_periods=1).sum()))
        _MF_CACHE = {(r.ts_code, str(r.trade_date)): float(r.net_5d)
                     for r in df.itertuples()}
        print(f"[ridge] 资金流面板 {len(_MF_CACHE):,} 条（{fs[-1].name}）", file=sys.stderr)
    except Exception as e:  # noqa: BLE001
        print(f"[ridge] ⚠ 资金流面板加载失败（{type(e).__name__}）", file=sys.stderr)
    return _MF_CACHE


def _build_rows(days, mkt, lims, th, hist, plan, idxmap, regime, gate=None, aux=None,
                horizons=None):
    """输出每日候选（含 T 特征与 T+1→T+3 个股/指数收益）。

    gate(day, theme) -> bool：PIT 题材闸门；None 表示不过滤（生产默认）。
    aux：扩展因子面板（load_ext_aux）；None 时只算 13 个基础特征。
    horizons：可选的多周期标签，如 `(2, 3, 5, 10)`；每项生成
      `stock_ret_<h>` / `excess_<h>`，含义是 **T+1 开盘 → T+h 开盘**（持有 h−1 日）。
      `h=3` 与主标签 `excess` 同值；`h=1` 是同日开盘（恒为 0），已拒绝。
      **默认 None**，生产与训练路径不增加任何字段。

    ★ 2026-11-12：量价公式与横截面聚合已抽到 `quant/factors/{price,context}.py`。
      本函数只负责**编排**（取当日截面 → 调纯函数 → 拼行），不再内联公式。
      口径未变：均额窗口不含当日、均线含当日、波动用样本标准差。
    """
    horizons = tuple(h for h in (horizons or ()) if isinstance(h, int) and h >= 2)
    _mf = _mf_panel()          # 资金流查表（缺失时为空 dict，特征退化为 0）
    out, streak, prev = {}, {}, set()
    for k in sorted(x for x in plan if isinstance(x, int)):
        if k + 3 >= len(days):
            continue
        day = days[k]
        orders = [o for o in plan[k]
                  if gate is None or gate(day, o.get("theme") or "")]
        if not orders:
            continue
        breadth = lu_ratio = float("nan")
        ind_med, ind_mom5 = {}, {}
        if aux:
            q = mkt.get(day) or {}
            breadth, tot = CF.breadth(q)
            lu_ratio = CF.limit_ratio(lims.get(day), tot)
            ind_med = CF.industry_median(q, aux["ind"])
            # 行业 5 日动量（中位数）：用 T 与 T-5 收盘
            q5 = mkt.get(days[k - 5]) if k >= 5 else {}
            ind_mom5 = CF.industry_momentum(q, q5, aux["ind"])
            pe_col = aux["pe_date"].get(day)
            pe_row = aux["pe"]["mat"][pe_col] if pe_col is not None else None
        today = {o["theme"] for o in orders}
        for t in today:
            streak[t] = streak.get(t, 0) + 1 if t in prev else 1
        prev = today
        entry_day, exit_day = days[k + 1], days[k + 3]
        ib1, ib2 = idxmap.get(entry_day), idxmap.get(exit_day)
        if ib1 is None or ib2 is None:
            continue
        idx_ret = float(ib2["open"]) / float(ib1["open"]) - 1
        # 多周期指数收益：只算「基准日 + h 仍在样本内且指数有开盘价」的周期
        idx_rets = {3: idx_ret}
        for h in horizons:
            if h == 3 or k + h >= len(days):
                continue
            ih = idxmap.get(days[k + h])
            if ih is not None:
                idx_rets[h] = float(ih["open"]) / float(ib1["open"]) - 1
        idx_t = idxmap.get(days[k])
        if idx_t is None:
            continue
        rows = []
        for od in orders:
            hh = hist.get(od["code"])
            b0 = (mkt.get(days[k]) or {}).get(od["code"])
            b1 = (mkt.get(entry_day) or {}).get(od["code"])
            b2 = (mkt.get(exit_day) or {}).get(od["code"])
            if not hh or not b0 or not b1 or not b2:
                continue
            # ★ 公司行动桥接：raw open 相除会把除权缺口算成暴跌，
            #   且与 short_horizon.simulate 的 pre_close 桥接口径不一致。
            tr_ret = open_to_open_tr(mkt, days, od["code"], k, 3)
            if tr_ret is None:
                continue
            p = bisect.bisect_left(hh["idx"], k)
            if not (0 <= p < len(hh["idx"])):
                continue
            cl, am, hi, lo = hh["c"], hh["amt"], hh["h"], hh["l"]
            if p < 20:                      # 20 日窗口不足，不造特征
                continue
            ma20 = PF.ma(cl, p, 20)
            dist20 = PF.dist_ma_pct(cl, p, 20, ma_value=ma20)
            theme = od["theme"]
            members = th.get(theme, set())
            peer_pct = [_safe((mkt[days[k]].get(c) or {}).get("pct_chg"))
                        for c in members if (mkt[days[k]].get(c))]
            heat = len((lims.get(days[k]) or set()) & members)
            atr = _safe(od.get("atr"))
            entry_mid = _safe(od.get("entry_mid"), 1.0)
            r = {
                "code": od["code"], "theme": theme,
                "dist20": dist20, "ma20_abs": abs(dist20),
                "lnamt": PF.log_amount(am, p), "vr": PF.vol_ratio(am, p),
                "pct": _safe(hh["pc"][p]),
                "mom3": PF.momentum(cl, p, 3),
                "ret5": PF.momentum(cl, p, 5),
                "close_pos": PF.close_position(cl, hi, lo, p),
                "heat": heat, "streak": streak.get(theme, 1),
                "rel_pct": _safe(hh["pc"][p]) - (statistics.median(peer_pct) if peer_pct else 0.0),
                "turnover": _safe(b0.get("turnover_rate")),
                "lncirc": math.log(max(_safe(b0.get("circ_mv")), 1.0)),
                "atr_pct": atr / entry_mid * 100 if entry_mid else 0.0,
                "gap": (_safe(b0.get("open")) / _safe(b0.get("pre_close"), 1.0) - 1) * 100,
                "idx_pct": _safe(idx_t.get("pct_chg")),
                "regime_up": float(regime.get(days[k]) == "up"),
                "net_inflow_5d": float(_mf.get((od["code"], day), 0.0)),
                "regime_down": float(regime.get(days[k]) == "down"),
                "signal_date": days[k],
                "amount_yuan": _safe(b0.get("amount")) * 1000,
                "stock_ret": tr_ret,
            }
            if aux:
                fv = (aux["flow"].get(day) or {}).get(od["code"]) or {}
                lg, elg, sm = _num(fv.get("lg")), _num(fv.get("elg")), _num(fv.get("sm"))
                lg5, elg5 = [], []
                for j in range(max(0, k - 4), k + 1):
                    f2 = (aux["flow"].get(days[j]) or {}).get(od["code"]) or {}
                    v1, v2 = _num(f2.get("lg")), _num(f2.get("elg"))
                    if v1 == v1:
                        lg5.append(v1)
                    if v2 == v2:
                        elg5.append(v2)
                pe_val = float("nan")
                if pe_row is not None:
                    ci = aux["pe_code"].get(od["code"])
                    if ci is not None:
                        pe_val = float(pe_row[ci])
                fin_row = None
                ds = aux["fin_dates"].get(od["code"])
                if ds:
                    fj = bisect.bisect_right(ds, day) - 1
                    if fj >= 0:
                        fin_row = aux["fin"].get(od["code"])[fj]
                roe = _num(fin_row[1]) if fin_row else float("nan")
                np_ = _num(fin_row[2]) if fin_row else float("nan")
                ocf = _num(fin_row[3]) if fin_row else float("nan")
                ind_key = aux["ind"].get(od["code"]) or "未知"
                med = ind_med.get(ind_key)
                pct_v = _safe(hh["pc"][p])
                r.update({
                    "pe_ttm": pe_val, "lg": lg, "elg": elg, "sm": sm,
                    "lg5": statistics.fmean(lg5) if lg5 else float("nan"),
                    "elg5": statistics.fmean(elg5) if elg5 else float("nan"),
                    "roe": roe,
                    "ocf_to_np": (ocf / np_) if np_ and abs(np_) > 1 else float("nan"),
                    "ind_rel": (pct_v - med) if med is not None else float("nan"),
                    "breadth": breadth, "lu_ratio": lu_ratio,
                })
                # ── 二次扩展：量价形态 / PE 分位 / 行业动量 / 资金流持续性 ──
                r["mom5"] = PF.momentum(cl, p, 5)
                r["mom10"] = PF.momentum(cl, p, 10)
                r["mom20"] = PF.momentum(cl, p, 20)
                r["vol20"] = PF.realized_vol(cl, p, 20)
                r["skew20"] = PF.skewness(cl, p, 20)
                r["rsi14"] = PF.rsi(cl, p, 14)
                r["boll_pos"] = PF.boll_position(cl, p, ma20, 20)
                r["new_high20"] = PF.new_high(cl, p, 20)
                r["amt_ratio"] = PF.amount_ratio(am, p)
                pe_pct = float("nan")
                ci2 = aux["pe_code"].get(od["code"])
                if pe_row is not None and ci2 is not None:
                    col = aux["pe"]["mat"][:pe_col + 1, ci2]
                    vals = [float(x) for x in col if x == x][-250:]
                    if vals:
                        pe_pct = sum(1 for x in vals if x <= pe_val) / len(vals)
                r["pe_pct"] = pe_pct
                lg_days = 0
                for j in range(k, max(k - 6, -1), -1):
                    v = _num((aux["flow"].get(days[j]) or {}).get(od["code"], {}).get("lg"))
                    if v == v and v > 0:
                        lg_days += 1
                    else:
                        break
                r["lg_days"] = float(lg_days)
                r["ind_mom5"] = ind_mom5.get(ind_key, float("nan"))
            # ── 候选因子（技术/财务质量/分析师/筹码/两融/预告）：缺失一律 NaN ──
            if aux is not None and "alt" in aux:
                r.update(ALT.candidate_features(aux["alt"], od["code"], day))
            r["excess"] = r["stock_ret"] - idx_ret
            if horizons:
                for h in horizons:
                    sr = tr_ret if h == 3 else open_to_open_tr(
                        mkt, days, od["code"], k, h)
                    ir = idx_rets.get(h)
                    r[f"stock_ret_{h}"] = sr if sr is not None else float("nan")
                    r[f"excess_{h}"] = (sr - ir) if (sr is not None and ir is not None) \
                        else float("nan")
            rows.append(r)
        if rows:
            # c_all3 横截面分位作为模型的一个特征，不是标签
            ordered = _c_all3([{"code": r["code"], "ma20": r["ma20_abs"],
                                "amt": math.exp(r["lnamt"]), "vr": r["vr"]} for r in rows])
            ranks = {x["code"]: i / max(len(rows) - 1, 1) for i, x in enumerate(ordered)}
            for r in rows:
                r["c3_rank"] = ranks[r["code"]]
            out[k] = rows
    return out


def _signals(rows_by_day, keys, scores=None, baseline=False, skip_range=RANGE_SKIP_BUY):
    sig = {}
    for k in keys:
        rows = [r for r in rows_by_day[k]
                if r.get("mom20") is None or float(r["mom20"]) <= MAX_MOM20_PCT]
        if not rows:
            continue
        if skip_range and not rows[0]["regime_up"] and not rows[0]["regime_down"]:
            continue
        if baseline:
            pick = _c_all3([{"code": r["code"], "ma20": r["ma20_abs"],
                             "amt": math.exp(r["lnamt"]), "vr": r["vr"]} for r in rows])[0]
            code = pick["code"]
        else:
            i = max(range(len(rows)), key=lambda j: scores[k][j])
            code = rows[i]["code"]
        r = next(x for x in rows if x["code"] == code)
        sig[k] = [{"code": code, "theme": r["theme"], "signal_date": r["signal_date"],
                   "amount_yuan": r["amount_yuan"]}]
    return sig


def _mean_excess(rows_by_day, signals) -> float | None:
    vals = []
    for k, sig in signals.items():
        code = sig[0]["code"]
        vals.extend(r["excess"] for r in rows_by_day[k] if r["code"] == code)
    return statistics.fmean(vals) * 100 if vals else None


def _report(name, days, mkt, signals, excess_mean=None):
    out = simulate(days, mkt, signals, ShortConfig(hold_days=3, capital=1_000_000, max_positions=3,
                                                   stop_pct=EXEC_STOP_PCT, exit_mode=EXEC_EXIT_MODE))
    raws = [t["exit_price"] / t["entry_price"] - 1 for t in out["trades"]]
    return {"name": name, "n": out["n_trades"], "win": out["win_pct"],
            "mean": out["mean_trade_pct"], "total": out["return_pct"],
            "mdd": out["max_drawdown_pct"], "raw_mean": statistics.fmean(raws) * 100 if raws else 0.0,
            "excess_mean": excess_mean,
            "unresolved": out.get("unresolved_positions")}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default=None)
    ap.add_argument("--end", default=None)
    ap.add_argument("--feature-set",
                    choices=("full", "prod", "ext", "v2", "sel", "flow", "sel3"), default="full")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--purge-days", type=int, default=3,
                    help="训练标签用到 T+purge_days，折边界必须剔除这些样本；0=旧口径（仅用于量化泄漏代价）")
    ap.add_argument("--theme-gate", choices=("off", "active", "listdate", "both"), default="off",
                    help="PIT 题材闸门：active=只保留 T 日有涨停的题材；listdate=剔除 T 日未上市概念")
    ap.add_argument("--save-model", default=None,
                    help="用全部已知标签训练最终 Ridge 并保存 joblib（供生产评分）")
    ap.add_argument("--dump-signals", default=None,
                    help="把 walk-forward 每日候选打分落盘（JSON），供选股效果研究使用；"
                         "★ 2026-11-26：此前研究脚本拿 plan 缓存当信号源，而 plan 里没有分数字段，"
                         "「按分数取第一」实际是取列表第一行 —— 必须用这里的真实打分。")
    ap.add_argument("--dump-model", default="ridge", choices=("ridge", "lgbm", "lgbm_ens", "c_all3"),
                    help="落盘用哪个模型的分数（生产是 ridge）")
    a = ap.parse_args()
    ensure_consistent()          # 注册表不自洽就拒绝训练，不静默带病出模型
    features = (FEATURES_FULL if a.feature_set == "full"
                else FEATURES_V2 if a.feature_set == "v2"
                else FEATURES_SEL if a.feature_set == "sel"
                else FEATURES_SEL3 if a.feature_set == "sel3"
                else FEATURES_FLOW if a.feature_set == "flow"
                else FEATURES_EXT if a.feature_set == "ext" else FEATURES_PROD)
    ext = a.feature_set in ("ext", "v2", "sel", "flow", "sel3")
    feat_val = _num if ext else _safe
    aux = load_ext_aux() if ext else None
    end, _ = B.resolve_trade_date(a.end)
    if not a.start:
        caches = sorted(B.CACHE_DIR.glob("marketx_*.pkl"), key=lambda f: f.stem.split("_")[1])
        a.start = caches[0].stem.split("_")[1] if caches else "20240102"
    pro = B.TX._pro()
    cal = pro.trade_cal(exchange="SSE", start_date=a.start, end_date=end)
    days = sorted(str(d) for d in cal[cal["is_open"] == 1]["cal_date"])
    mkt = B.TX.load_market(pro, days)
    lims = B.TX.load_limits(pro, days)
    days = [d for d in days if d in mkt]
    th = B.PF.load_themes_cached(pro, 40)
    hist = B.OF.build_hist_ohlc(mkt, days, set().union(*th.values()))
    plan = B.build_plans(days, mkt, lims, th, hist, 1, 3,
                         tp_mult=6.0, stop_mult=12.0, selector_mode="small")
    idx = pro.index_daily(ts_code="000001.SH", start_date=days[0], end_date=days[-1]).sort_values("trade_date")
    idxmap = {str(r["trade_date"]): r for _, r in idx.iterrows()}
    regime = B.TX.market_regime(pro, days)
    from quant.theme_pit import make_gate
    gate = make_gate(a.theme_gate)
    rows = _build_rows(days, mkt, lims, th, hist, plan, idxmap, regime, gate=gate, aux=aux)
    print(f"研究集：{len(rows)} 个信号日，{sum(len(v) for v in rows.values())} 条候选")

    try:
        import numpy as np
        from lightgbm import LGBMRegressor
    except ImportError as e:
        print(f"缺模型依赖：{e}", file=sys.stderr)
        return 2

    folds = [("2024-2025H1", "20241231", "20250101", "20250630"),
             ("2024-2025H2", "20250630", "20250701", "20251231"),
             ("2024-2026", "20251231", "20260101", "20261231")]
    model_names = ("c_all3", "ridge", "lgbm", "lgbm_ens")
    all_keys = {m: [] for m in model_names}
    all_scores = {m: {} for m in ("ridge", "lgbm", "lgbm_ens")}
    reports = []
    for fname, train_end, test_start, test_end in folds:
        # purge：训练信号的 T+a.purge_days 必须严格早于测试首日，
        # 否则训练标签已包含测试期价格，形成边界泄漏。
        pdays = max(0, a.purge_days)
        train_keys = [k for k in rows if days[k] <= train_end
                      and (pdays == 0 or days[min(k + pdays, len(days) - 1)] < test_start)]
        test_keys = [k for k in rows if test_start <= days[k] <= test_end]
        Xtr = [[feat_val(r[f]) for f in features] for k in train_keys for r in rows[k]]
        ytr = [r["excess"] for k in train_keys for r in rows[k]]
        if len(Xtr) < 100 or not test_keys:
            continue
        Xtr = np.asarray(Xtr); ytr = np.asarray(ytr)
        models = {
            "ridge": _ridge_pipeline(ext),
            "lgbm": LGBMRegressor(n_estimators=120, learning_rate=0.03, num_leaves=15,
                                  min_child_samples=50, reg_lambda=5.0, subsample=0.8,
                                  colsample_bytree=0.8, random_state=a.seed, n_jobs=2, verbosity=-1),
        }
        for name, model in models.items():
            model.fit(Xtr, ytr)
            for k in test_keys:
                X = np.asarray([[feat_val(r[f]) for f in features] for r in rows[k]])
                all_scores[name][k] = model.predict(X)
        # 五种子集成：同参数只改随机种子，预测取均值；减少单种子过拟合/抽签。
        ens_models = []
        for seed in (7, 11, 23, 31, 47):
            m = LGBMRegressor(n_estimators=120, learning_rate=0.03, num_leaves=15,
                              min_child_samples=50, reg_lambda=5.0, subsample=0.8,
                              colsample_bytree=0.8, random_state=seed, n_jobs=2, verbosity=-1)
            m.fit(Xtr, ytr)
            ens_models.append(m)
        for k in test_keys:
            X = np.asarray([[feat_val(r[f]) for f in features] for r in rows[k]])
            all_scores["lgbm_ens"][k] = np.mean([m.predict(X) for m in ens_models], axis=0)
        for name in all_keys:
            all_keys[name].extend(test_keys)
        print(f"[fold] {fname}: train={len(Xtr)} test_days={len(test_keys)}")

    for name in model_names:
        keys = all_keys[name]
        sig = _signals(rows, keys, all_scores.get(name), baseline=(name == "c_all3"))
        reports.append(_report(name, days, mkt, sig, _mean_excess(rows, sig)))

    # ★ walk-forward 信号落盘：{日期: [{code, theme, score}]}（按分数降序），
    #   这是「真实的生产代理」——plan 缓存没有分数，不能用它排名。
    if a.dump_signals:
        _dl = Path(a.dump_signals)
        _dl.parent.mkdir(parents=True, exist_ok=True)
        _dump = {"generated_at": datetime.now().isoformat(timespec="seconds"),
                 "model": a.dump_model, "feature_set": a.feature_set,
                 "folds": [f[0] for f in folds], "days": {}}
        if a.dump_model == "c_all3":
            # 规则基线：按 _c_all3 排序（与 _signals baseline 同一实现），分数用名次倒数
            for _k in sorted(all_keys.get("ridge") or []):
                _rows = rows[_k]
                if not _rows:
                    continue
                _ord = _c_all3([{"code": r["code"], "ma20": r["ma20_abs"],
                                 "amt": math.exp(r["lnamt"]), "vr": r["vr"]} for r in _rows])
                _idx = {r["code"]: j for j, r in enumerate(_rows)}
                _dump["days"][days[_k]] = [
                    {"code": x["code"], "theme": _rows[_idx[x["code"]]].get("theme", ""),
                     "score": round(1.0 - i / max(len(_ord) - 1, 1), 4)}
                    for i, x in enumerate(_ord[:10])]
            _dl.write_text(json.dumps({"generated_at": _dump["generated_at"],
                                       "model": "c_all3", "feature_set": "",
                                       "folds": _dump["folds"],
                                       "days": _dump["days"]}, ensure_ascii=False),
                           encoding="utf-8")
            print(f"[dump] c_all3 信号 {len(_dump['days'])} 天 → {_dl}")
        else:
            _sc = all_scores.get(a.dump_model) or {}
            for _k in sorted(all_keys.get(a.dump_model) or []):
                _scs = _sc.get(_k)
                if _scs is None:
                    continue
                _rows = rows[_k]
                _order = sorted(range(len(_rows)), key=lambda j: -float(_scs[j]))
                _dump["days"][days[_k]] = [
                    {"code": _rows[j]["code"], "theme": _rows[j].get("theme", ""),
                     "score": round(float(_scs[j]), 4)} for j in _order[:10]]
        _dl.write_text(json.dumps(_dump, ensure_ascii=False), encoding="utf-8")
        print(f"[dump] walk-forward 信号 {len(_dump['days'])} 天 → {_dl}")

    # 按折段报告（同一折的测试日）
    for name in model_names:
        for fname, train_end, test_start, test_end in folds:
            keys = [k for k in all_keys[name] if test_start <= days[k] <= test_end]
            sig = _signals(rows, keys, all_scores.get(name), baseline=(name == "c_all3"))
            reports.append(_report(f"{name}@{fname.split('-')[-1]}", days, mkt, sig,
                                   _mean_excess(rows, sig)))
            if name in ("c_all3", "ridge", "lgbm_ens"):
                sig2 = _signals(rows, keys, all_scores.get(name), baseline=(name == "c_all3"),
                                skip_range=True)
                reports.append(_report(f"{name}+noRange@{fname.split('-')[-1]}", days, mkt, sig2,
                                       _mean_excess(rows, sig2)))

    # 震荡过滤叠加（生产现行规则），只影响信号日，不改模型。
    for name in ("c_all3", "ridge", "lgbm_ens"):
        sig = _signals(rows, all_keys[name], all_scores.get(name),
                       baseline=(name == "c_all3"), skip_range=True)
        reports.append(_report(name + "+noRange", days, mkt, sig, _mean_excess(rows, sig)))

    print(f"\n{'方案':18s}{'笔数':>6s}{'胜率':>8s}{'均笔净':>9s}{'累计净':>10s}"
          f"{'最大回撤':>10s}{'均笔毛':>9s}{'均笔超额':>10s}")
    for r in reports:
        ex = f"{r['excess_mean']:+.2f}%" if r["excess_mean"] is not None else "—"
        print(f"{r['name']:18s}{r['n']:>6d}{(r['win'] or 0):>7.1f}%"
              f"{(r['mean'] or 0):>+8.2f}%{r['total']:>+9.1f}%{-r['mdd']:>+9.1f}%"
              f"{r['raw_mean']:>+8.2f}%{ex:>10s}")

    suffix = f"_purge{a.purge_days}" if a.purge_days != 3 else ""
    gate_suffix = "" if a.theme_gate == "off" else f"_{a.theme_gate}"
    out = ROOT / "artifacts" / f"excess_model_{a.feature_set}_s{a.seed}{suffix}{gate_suffix}.json"
    out.write_text(json.dumps({"features": features, "folds": folds,
                               "theme_gate": a.theme_gate, "reports": reports},
                              ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"结果 → {out.relative_to(ROOT)}")

    if a.save_model:
        import joblib
        keys = sorted(rows)
        X = np.asarray([[feat_val(r[f]) for f in features] for k in keys for r in rows[k]])
        y = np.asarray([r["excess"] for k in keys for r in rows[k]])
        final = _ridge_pipeline(ext)
        final.fit(X, y)
        mp = Path(a.save_model)
        mp.parent.mkdir(parents=True, exist_ok=True)
        # ★ 2026-11-30：把生产过滤一起写进 bundle。否则每日重训会把它丢掉，
        #   quant/excess_ridge.sort_rows 就不再按「大盘>0.5% & 宽度>55%」拦单。
        joblib.dump({"model": final, "features": features,
                     "trained_through": days[keys[-1]], "n_samples": len(y),
                     "target": "stock(T+1 open→T+3 open) − SSE同期",
                     "label": "pre_close_bridged_total_return",
                     "purge_days_eval": a.purge_days,
                     "feature_spec": "lncirc=ln(circ_mv万元); lnamt=ln(20日均额千元); c3_rank=20日均额",
                     "filter": {"score_min": 0.0, "idx_min": 0.5, "breadth_min": 0.55}}, mp)
        print(f"最终 Ridge 已保存 → {mp}（{len(y)} 样本，训练至 {days[keys[-1]]}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
