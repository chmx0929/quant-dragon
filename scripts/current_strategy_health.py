# -*- coding: utf-8 -*-
"""当前策略健康读数：Ridge base13 Top1 / 3 日 / 3 仓，对比上证与宽基。

为什么单独跑
------------
`scripts/strategy_health.py` 的 LAST_RUN 指向 **2024-01~2026-10 的挂单几何**
（tp6/stop12/120 + small），不是当前生产的 Ridge 3 日口径。直接拿它的
“滚动 12M +8.06%”判断“当前系统失效”，会把旧策略的衰减误算到新策略上。

口径
----
- 策略：Ridge(base13) 每日 Top1、每题材 1 只、最多 3 仓、持 3 日、真实费用；
- 基准：上证 000001.SH；宽基代理：中证500 000905.SH、中证1000 000852.SH；
- 滚动 12 个月年化：月度权益，`(末/首)^(12/月数)-1`；
- 不含未来数据；训练/测试沿用 `train_ridge` 的三折。

产物：artifacts/current_strategy_health.json
"""
from __future__ import annotations

import json
import statistics
from datetime import datetime
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import scripts.excess_model as EM
from quant.backtest.short_horizon import ShortConfig, simulate
from scripts.backtest_report import load_panel
from scripts.factor_ablation import train_ridge
from scripts.portfolio_opt import topn_signals
from scripts.strategy_health import rolling_ann
from scripts.backtest_plan_portfolio import resolve_trade_date
from config.strategy import (EXEC_EXIT_MODE, EXEC_STOP_PCT, MAX_MOM20_PCT,
                             RANGE_SKIP_BUY, STOP_ATR_MULT)
from config.production import CONTRACT_HASH


def monthly_curve(dates, curve):
    out, month = [], None
    for d, v in zip(dates, curve):
        m = d[:6]
        if m != month:
            out.append([d, float(v)])
            month = m
        else:
            out[-1] = [d, float(v)]
    return out


def cagr(curve):
    if len(curve) < 2 or curve[0] <= 0:
        return None
    return round(((curve[-1] / curve[0]) ** (252 / len(curve)) - 1) * 100, 2)


def cagr_monthly(mc):
    """月度序列年化：按实际月数，不按 252 个交易日。"""
    if len(mc) < 2 or mc[0][1] <= 0:
        return None
    n = len(mc) - 1
    return round(((mc[-1][1] / mc[0][1]) ** (12 / n) - 1) * 100, 2)


def mdd(curve):
    peak, dd = -1e9, 0.0
    for v in curve:
        peak = max(peak, v)
        dd = min(dd, v / peak - 1)
    return round(dd * 100, 2)


def index_monthly(pro, code, days):
    df = pro.index_daily(ts_code=code, start_date=days[0], end_date=days[-1])
    rows = df.sort_values("trade_date").to_dict("records")
    mp = {str(r["trade_date"]): float(r["close"]) for r in rows}
    out, month = [], None
    for d in days:
        if d not in mp:
            continue
        m = d[:6]
        if m != month:
            out.append([d, mp[d]])
            month = m
        else:
            out[-1] = [d, mp[d]]
    return out


def main() -> int:
    print("[1/3] 加载当前策略面板…", flush=True)
    aux = EM.load_ext_aux()
    # ★ 2026-11-17：终点必须随最近已完成交易日移动，禁止写死。
    #   此前写死 20261112，导致 11-17 的健康读数仍停在 11-12。
    _end, _src = resolve_trade_date(None)
    days, mkt, idxmap, rows = load_panel(start="20220104", end=_end, aux=aux)
    print(f"      {len(rows)} 日 / {sum(len(v) for v in rows.values())} 候选", flush=True)

    print("[2/3] 训练 Ridge 并模拟当前口径…", flush=True)
    # 训练集保持与生产模型一致（不先过滤 mom20）；mom20 只作用于选股候选。
    scores, keys = train_ridge(rows, days, EM.FEATURES_PROD)
    sel_rows, sel_scores = {}, {}
    for k in keys:
        pairs = [(r, s) for r, s in zip(rows[k], scores[k])
                 if r.get("mom20") is None or float(r["mom20"]) <= MAX_MOM20_PCT]
        if pairs:
            sel_rows[k] = [p[0] for p in pairs]
            sel_scores[k] = [p[1] for p in pairs]
    print(f"      选股候选 {sum(len(v) for v in sel_rows.values())}（mom20 过滤后）", flush=True)
    sig = topn_signals(sel_rows, sorted(sel_rows), sel_scores, 1, skip_range=RANGE_SKIP_BUY)
    res = simulate(days, mkt, sig, ShortConfig(hold_days=3, capital=1_000_000,
                                               max_positions=3, per_theme=1,
                                               stop_pct=EXEC_STOP_PCT,
                                               exit_mode=EXEC_EXIT_MODE),
                   start=min(keys), end=max(keys) + 4)
    dates, curve = res["dates"], res["equity_curve"]
    m_curve = monthly_curve(dates, curve)
    ser = rolling_ann(m_curve)
    last_roll = ser[-1][1] if ser else None
    med_roll = round(statistics.median(v for _, v in ser), 2) if ser else None

    print("[3/3] 计算上证/中证500/中证1000…", flush=True)
    import scripts.backtest_plan_portfolio as B
    pro = B.TX._pro()
    idx = {}
    for code, name in (("000001.SH", "上证"), ("000905.SH", "中证500"), ("000852.SH", "中证1000")):
        mc = index_monthly(pro, code, dates)
        s = rolling_ann(mc)
        idx[name] = {
            "total": round((mc[-1][1] / mc[0][1] - 1) * 100, 2) if mc else None,
            "cagr": cagr_monthly(mc),
            "mdd": mdd([v for _, v in mc]),
            "roll12": s[-1][1] if s else None,
            "roll_median": round(statistics.median(v for _, v in s), 2) if s else None,
        }

    def _last_before(month: str):
        vals = [v for d, v in m_curve if d[:6] < month]
        return vals[-1] if vals else None

    def _last_in(month: str):
        vals = [v for d, v in m_curve if d[:6] == month]
        return vals[-1] if vals else None

    _last = m_curve[-1][1]
    _ytd_base = _last_before("202601")
    _6m_base = _last_in("202605")
    _2025h2_base = _last_in("202506")
    _stop_mode = ("不设保护止损" if EXEC_STOP_PCT <= 0
                  else f"保护止损{EXEC_STOP_PCT:.0f}%")
    _range_mode = "跳range" if RANGE_SKIP_BUY else "不跳range"
    _label = (f"Ridge(base13) Top1 / 3日 / 3仓 / 每题材1只 / {_stop_mode} / "
              f"第3日{EXEC_EXIT_MODE}退 / {_range_mode} / mom20<={MAX_MOM20_PCT:.0f}% / "
              f"回测不含12ATR灾难止损")
    out = {
        "strategy": _label,
        "period": [dates[0], dates[-1]],
        "total": res["return_pct"], "cagr": cagr(curve), "mdd": mdd(curve),
        "n_trades": res["n_trades"], "win": res["win_pct"],
        "roll12": last_roll, "roll_median": med_roll,
        "ytd_2026": round((_last / _ytd_base - 1) * 100, 2) if _ytd_base else None,
        "last6m": round((_last / _6m_base - 1) * 100, 2) if _6m_base else None,
        "h2_2025": round((_last_in("202512") / _2025h2_base - 1) * 100, 2)
                   if _2025h2_base and _last_in("202512") else None,
        "monthly": m_curve,
        "equity_monthly": m_curve,
        "dates": dates,
        "label": _label,
        "contract_hash": CONTRACT_HASH,
        "live_stop_atr_mult": float(STOP_ATR_MULT),
        "live_stop_note": "实盘计划另含 12ATR 灾难止损；本回测只按时间退出",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "window": {"start": dates[0], "end": dates[-1]},
        "rolling_series": [{"date": d, "ann": v} for d, v in ser],
        "benchmarks": idx,
        "alpha_vs_sse_cagr": (round(cagr(curve) - idx["上证"]["cagr"], 2)
                              if cagr(curve) is not None and idx["上证"]["cagr"] is not None else None),
        "alpha_vs_sse_roll12": (round(last_roll - idx["上证"]["roll12"], 2)
                                if last_roll is not None and idx["上证"]["roll12"] is not None else None),
    }
    p = ROOT / "artifacts" / "current_strategy_health.json"
    p.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    # 供 strategy_health.py 直接读的“当前策略健康”产物（与回测产物同构）
    hp = ROOT / "artifacts" / "health_equity_current.json"
    hp.write_text(json.dumps({
        "window": out["window"], "label": out["label"],
        "generated_at": out["generated_at"],
        "total_return_pct": out["total"],
        "max_drawdown_pct": out["mdd"],
        "equity_monthly": out["equity_monthly"],
        "ytd_2026": out["ytd_2026"], "last6m": out["last6m"],
        "roll12": out["roll12"], "contract_hash": out["contract_hash"],
        "live_stop_atr_mult": out["live_stop_atr_mult"],
        "live_stop_note": out["live_stop_note"],
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: out[k] for k in ("period", "total", "cagr", "mdd", "n_trades",
                                         "win", "roll12", "roll_median", "benchmarks",
                                         "alpha_vs_sse_cagr", "alpha_vs_sse_roll12")},
                     ensure_ascii=False, indent=1))
    print(f"结果 → {p.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
