# -*- coding: utf-8 -*-
"""同一题材候选池内：Ridge 强势股 vs 超跌股，3 日持有的同口径对照。

为什么不用全市场裸信号
----------------------
全市场“趋势回踩 vs 超跌”裸跑两套都亏 80%~96%（见
`strategy_oversold_compare.py`）：没有题材池、没有环境过滤，结论不可迁移到线上。
本脚本复用生产同一套候选池（`load_panel` 的 plan rows）与同一 Ridge 训练口径，
只把“每天买谁”从 `Ridge 分数最高` 换成 `RSI 最低`，其余完全相同：
- 同一 `keys`（2025H1/2025H2/2026 三折测试日）；
- 同一 `short_horizon.simulate`（T+1 开盘、持 3 日、真实费用、整手、容量）；
- 同一 `ShortConfig(capital=1e6, max_positions=3, per_theme=1)`。

信号
----
- 现行：Ridge(base13) 分数 Top1，且排除震荡市（生产 `topn_signals` 默认）。
- 超跌：候选池内 `rsi14 < 35` 且 `mom20 < -10%`，按 RSI 升序取第 1（每题材 1 只）；
  分别测试「也排除震荡市」与「不排震荡市（允许恐慌日买）」。
- 超跌·严格：`rsi14 < 30` 且 `mom20 < -15%`。

输出：artifacts/oversold_vs_current.json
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
from scripts.backtest_report import load_panel
from scripts.factor_ablation import train_ridge
from scripts.portfolio_opt import topn_signals


def _num(v):
    try:
        x = float(v)
        return x if math.isfinite(x) else None
    except (TypeError, ValueError):
        return None


def oversold_signals(rows, keys, rsi_max=35.0, mom_min=-0.10, skip_range=True):
    sig = {}
    for k in keys:
        rr = rows.get(k) or []
        if not rr:
            continue
        if skip_range and not rr[0].get("regime_up") and not rr[0].get("regime_down"):
            continue
        picks = []
        for r in rr:
            rsi, mom = _num(r.get("rsi14")), _num(r.get("mom20"))
            if rsi is None or mom is None or rsi >= rsi_max or mom >= mom_min:
                continue
            picks.append((rsi, r))
        picks.sort(key=lambda x: (x[0], x[1]["code"]))
        seen, out = set(), []
        for _, r in picks:
            if r["theme"] in seen:
                continue
            seen.add(r["theme"])
            out.append({"code": r["code"], "theme": r["theme"],
                        "signal_date": r["signal_date"],
                        "amount_yuan": r["amount_yuan"]})
            break
        if out:
            sig[k] = out
    return sig


def metric(res):
    curve = res["equity_curve"]
    if len(curve) < 2:
        return {}
    ret = curve[-1] / curve[0] - 1
    rets = [curve[i] / curve[i - 1] - 1 for i in range(1, len(curve))
            if curve[i - 1] > 0]
    ann = (1 + ret) ** (252 / len(rets)) - 1 if rets else 0
    vol = statistics.stdev(rets) * math.sqrt(252) if len(rets) > 1 else 0
    return {"total": res["return_pct"], "ann": round(ann * 100, 2),
            "vol": round(vol * 100, 2),
            "sharpe": round((ann - 0.02) / vol, 2) if vol else None,
            "mdd": res["max_drawdown_pct"], "n": res["n_trades"],
            "win": res["win_pct"]}


def main() -> int:
    print("[1/3] 加载候选池…", flush=True)
    aux = EM.load_ext_aux()
    days, mkt, _idx, rows = load_panel(aux=aux)
    print(f"      {len(rows)} 个信号日 / {sum(len(v) for v in rows.values())} 条候选",
          flush=True)

    print("[2/3] 训练现行 Ridge 并生成信号…", flush=True)
    scores, keys = train_ridge(rows, days, EM.FEATURES_PROD)
    current = topn_signals(rows, keys, scores, 1)
    variants = {
        "现行·Ridge强势Top1": current,
        "超跌·RSI35/跌10%/排震荡": oversold_signals(rows, keys),
        "超跌·RSI35/跌10%/不排震荡": oversold_signals(rows, keys, skip_range=False),
        "超跌·RSI30/跌15%/排震荡": oversold_signals(rows, keys, rsi_max=30, mom_min=-0.15),
        "超跌·RSI30/跌15%/不排震荡": oversold_signals(rows, keys, rsi_max=30, mom_min=-0.15,
                                                skip_range=False),
    }

    print("[3/3] 同口径 3 日持有模拟…", flush=True)
    cfg = ShortConfig(hold_days=3, capital=1_000_000, max_positions=3, per_theme=1)
    out = []
    for name, sig in variants.items():
        res = simulate(days, mkt, sig, cfg, start=min(keys), end=max(keys) + 4)
        m = metric(res)
        m["name"] = name
        m["signals"] = sum(len(v) for v in sig.values())
        out.append(m)
        print(f"{name:28s}{m['total']:>+8.2f}%  年化 {m['ann']:>+7.2f}%  "
              f"MDD {m['mdd']:>6.2f}%  笔数 {m['n']:>4d}  胜率 {m['win']:>5.1f}%",
              flush=True)

    p = ROOT / "artifacts" / "oversold_vs_current.json"
    p.write_text(json.dumps({"period": [days[min(keys)], days[max(keys)]],
                             "results": out}, ensure_ascii=False, indent=2),
                 encoding="utf-8")
    print(f"结果 → {p.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
