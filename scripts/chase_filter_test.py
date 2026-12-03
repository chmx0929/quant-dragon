# -*- coding: utf-8 -*-
"""“不追高”过滤器回测：在同一 Ridge 选股上，加入候选层硬过滤后效果如何。

背景（2026-11-13 事后核验）
--------------------------
近 14 条可核验推荐里，只有 6 条真正触及买区；这 6 条到 11-12 全部亏损，
平均 −1.89%，胜率 0%。未成交的 8 条里反而有上涨的 —— 典型的**买区逆向选择**：
价格弱到能成交时，往往还在继续弱。

测试的过滤器（候选层，不换模型、不换持有期）
--------------------------------------------
- `pct_max`：信号日涨幅上限（不追当日大阳线）
- `dist20_max`：收盘距 MA20 的上限（不买离均线太远的）
- `vr_max`：量比上限（不买放量过头的）
- 组合：三者同时满足

选股仍是 Ridge(base13) 分数排序、每题材 1 只、Top1/日；执行仍是 T+1 开盘、
持 3 日、max 3 仓、真实费用。唯一变化是「候选不满足过滤器就跳到下一只」。

输出：artifacts/chase_filter_test.json
"""
from __future__ import annotations

import json
import math
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import scripts.excess_model as EM
from quant.backtest.short_horizon import ShortConfig, simulate
from scripts.backtest_report import FOLDS, load_panel
from scripts.factor_ablation import train_ridge


def _num(v):
    try:
        x = float(v)
        return x if math.isfinite(x) else None
    except (TypeError, ValueError):
        return None


def pick_filtered(rows, scores, key, flt):
    rr = rows.get(key) or []
    if not rr:
        return []
    if not rr[0].get("regime_up") and not rr[0].get("regime_down"):
        return []          # 与生产 topn_signals 一致：震荡市不买
    order = sorted(range(len(rr)), key=lambda i: (-scores[key][i], rr[i]["code"]))
    seen, out = set(), []
    for i in order:
        r = rr[i]
        pct, d20, vr = _num(r.get("pct")), _num(r.get("dist20")), _num(r.get("vr"))
        m5, m20 = _num(r.get("mom5")), _num(r.get("mom20"))
        if flt.get("pct_max") is not None and (pct is None or pct > flt["pct_max"]):
            continue
        if flt.get("dist20_max") is not None and (d20 is None or d20 > flt["dist20_max"]):
            continue
        if flt.get("vr_max") is not None and (vr is None or vr > flt["vr_max"]):
            continue
        if flt.get("mom5_max") is not None and (m5 is None or m5 > flt["mom5_max"]):
            continue
        if flt.get("mom20_max") is not None and (m20 is None or m20 > flt["mom20_max"]):
            continue
        if r["theme"] in seen:
            continue
        seen.add(r["theme"])
        out.append({"code": r["code"], "theme": r["theme"],
                    "signal_date": r["signal_date"], "amount_yuan": r["amount_yuan"]})
        break
    return out


def fold_metrics(res):
    dates, curve = res["dates"], res["equity_curve"]
    out = {}
    for name, _tr, start, end in FOLDS:
        idx = [i for i, d in enumerate(dates) if start <= d <= end]
        if not idx:
            out[name] = None
            continue
        i0, i1 = idx[0], idx[-1]
        out[name] = round((curve[i1] / curve[i0 - 1] - 1) * 100, 2) if i0 > 0 else None
    return out


def metric(res):
    curve = res["equity_curve"]
    if len(curve) < 2:
        return {}
    ret = curve[-1] / curve[0] - 1
    rets = [curve[i] / curve[i - 1] - 1 for i in range(1, len(curve)) if curve[i - 1] > 0]
    ann = (1 + ret) ** (252 / len(rets)) - 1 if rets else 0
    vol = statistics.stdev(rets) * math.sqrt(252) if len(rets) > 1 else 0
    return {"total": res["return_pct"], "ann": round(ann * 100, 2),
            "vol": round(vol * 100, 2),
            "sharpe": round((ann - 0.02) / vol, 2) if vol else None,
            "mdd": res["max_drawdown_pct"], "n": res["n_trades"],
            "win": res["win_pct"], "mean": res["mean_trade_pct"],
            "hold": res["mean_hold_days"]}


def main() -> int:
    print("[1/3] 加载候选池…", flush=True)
    aux = EM.load_ext_aux()
    days, mkt, _idx, rows = load_panel(aux=aux)
    print(f"      {len(rows)} 日 / {sum(len(v) for v in rows.values())} 候选", flush=True)

    print("[2/3] 训练 Ridge…", flush=True)
    scores, keys = train_ridge(rows, days, EM.FEATURES_PROD)

    variants = {
        "基线（无过滤）": {},
        "不追高：pct<=3%": {"pct_max": 3.0},
        "不追高：pct<=2%": {"pct_max": 2.0},
        "不偏离：dist20<=5%": {"dist20_max": 5.0},
        "不放量：vr<=1.8": {"vr_max": 1.8},
        "组合：pct<=3 & dist20<=5 & vr<=2": {"pct_max": 3.0, "dist20_max": 5.0, "vr_max": 2.0},
        "不追涨：mom5<=10%": {"mom5_max": 10.0},
        "不追涨：mom20<=10%": {"mom20_max": 10.0},
        "不追涨：mom20<=15%": {"mom20_max": 15.0},
        "不追涨：mom20<=20%": {"mom20_max": 20.0},
        "不追涨：mom20<=25%": {"mom20_max": 25.0},
        "组合：mom5<=10 & dist20<=5": {"mom5_max": 10.0, "dist20_max": 5.0},
    }
    cfg = ShortConfig(hold_days=3, capital=1_000_000, max_positions=3, per_theme=1)
    print("[3/3] 模拟…", flush=True)
    out = []
    for name, flt in variants.items():
        sig = {k: pick_filtered(rows, scores, k, flt) for k in keys}
        sig = {k: v for k, v in sig.items() if v}
        res = simulate(days, mkt, sig, cfg, start=min(keys), end=max(keys) + 4)
        m = metric(res)
        m["name"] = name
        m["signals"] = sum(len(v) for v in sig.values())
        m["folds"] = fold_metrics(res)
        out.append(m)
        print(f"{name:34s}{m['total']:>+8.2f}%  MDD {m['mdd']:>6.2f}%  "
              f"笔数 {m['n']:>4d}  胜率 {m['win']:>5.1f}%  均笔 {m['mean']:>+6.3f}%  "
              f"分折 {m['folds']}", flush=True)

    p = ROOT / "artifacts" / "chase_filter_test.json"
    p.write_text(json.dumps({"period": [days[min(keys)], days[max(keys)]],
                             "results": out}, ensure_ascii=False, indent=2),
                 encoding="utf-8")
    print(f"结果 → {p.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
