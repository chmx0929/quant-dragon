# -*- coding: utf-8 -*-
"""高速批量回测（一次加载 + 一次建计划，批量评估）—— 用于大规模参数扫描。

为什么要它
  `backtest_plan_portfolio.py` 每次启动都要重载行情、重建计划（≈40–90s），
  一晚只能跑十几个配置。本脚本把"加载/建计划"与"评估"解耦：
  同一窗口内**只加载一次、只建一份计划**，然后用不同 cfg 反复调用 `simulate()`。
  只影响模拟层的参数（入场口径/每日上限/仓位上限/健康度/移动止损/切亏损/运行时ATR几何）
  全部可在秒级扫完；只有改变"选哪些票"的开关（selector/per_theme/过滤）才需要新计划。

口径与主回测完全一致（直接复用 simulate 与 build_plans），
因此结果可与 `backtest_plan_portfolio.py` 对照。

用法
  python scripts/fast_sweep.py --window is     # 样本内
  python scripts/fast_sweep.py --window oos    # 样本外
  python scripts/fast_sweep.py --window both   # 两窗口都跑并按 OOS 排序（默认）
输出：data/optimize/fast_sweep_<window>.jsonl + 控制台 Top 榜
"""
from __future__ import annotations

import argparse
import itertools
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import scripts.backtest_plan_portfolio as B   # noqa: E402

WIN = {"is": ("20240102", "20250630"), "oos": ("20250701", "20261027")}
OUT = ROOT / "data" / "optimize"
BASE_OOS = {"cagr": 11.88, "dd": 22.92}


def load(win: tuple[str, str], per_theme: int = 1, min_limit: int = 3,
         selector: str = "small", tp_mult: float = 6.0, stop_mult: float = 12.0):
    pro = B.TX._pro()
    cal = pro.trade_cal(exchange="SSE", start_date=win[0], end_date=win[1])
    days = sorted(str(d) for d in cal[cal["is_open"] == 1]["cal_date"])
    mkt = B.TX.load_market(pro, days)
    lims = B.TX.load_limits(pro, days)
    days = [d for d in days if d in mkt]
    th = B.PF.load_themes_cached(pro, 40)
    hist = B.OF.build_hist_ohlc(mkt, days, set().union(*th.values()))
    # ★ 必须显式传几何与 selector：不传会退化成 tp_mult=None + SELECTOR_RANDOM，
    #   与线上口径完全不同（本次实测：基线在 OOS 跑出 −16.14%，而 CLI 是 +15.91%）。
    plan = B.build_plans(days, mkt, lims, th, hist, per_theme, min_limit,
                         tp_mult=tp_mult, stop_mult=stop_mult,
                         selector_mode=selector)
    regime = B.TX.market_regime(pro, days)
    return days, mkt, hist, plan, regime


def mk_cfg(**kw) -> dict:
    cfg = {"source": "B2", "max_pos": 20, "per_theme": 1,
           "allowed_regimes": ("up", "down", "range", "unknown"),
           "max_hold": 120, "init_cash": B.INIT_CASH, "label": ""}
    cfg.update(kw)
    return cfg


def sweep(days, mkt, hist, plan, regime, grid: list[dict]) -> list[dict]:
    out = []
    for kw in grid:
        cfg = mk_cfg(**kw)
        try:
            r = B.simulate(cfg, days, mkt, hist, plan, regime)
        except Exception as e:  # noqa: BLE001
            continue
        out.append({"cfg": {k: v for k, v in kw.items() if k != "allowed_regimes"},
                    "ret": r.get("total_return_pct"), "cagr": r.get("cagr_pct"),
                    "dd": r.get("max_drawdown_pct"), "trades": r.get("n_trades"),
                    "win": r.get("win_rate_pct"), "avg": r.get("avg_ret_pct")})
    return out


def build_grid() -> list[dict]:
    """分阶段：先扫模拟层（秒级），再叠加运行时几何。"""
    g = []
    for entry_open, mnpd, health, mpos, cut, trail in itertools.product(
            (True, False), (0, 2, 3, 5), (False, True), (10, 20), (None, 30), (None, 3.0)):
        kw = {"entry_at_open": entry_open, "max_new_per_day": mnpd,
              "max_pos": mpos, "cut_loser_days": cut, "trail_atr": trail,
              "label": f"e{int(entry_open)}mn{mnpd}h{int(health)}p{mpos}c{cut}t{trail}"}
        if health:
            kw["health_scale"] = True
            kw["health_win"] = 60
        g.append(kw)
    return g


def build_geom_grid() -> list[dict]:
    g = []
    for tp_a, st_a, hold in itertools.product((3.0, 4.0, 6.0, 8.0), (6.0, 12.0, None), (60, 120)):
        for entry_open in (True, False):
            kw = {"entry_at_open": entry_open, "max_hold": hold,
                  "rt_tp_atr": tp_a,
                  "label": f"tp{tp_a}atr/st{st_a}/h{hold}/e{int(entry_open)}"}
            if st_a is None:
                kw["rt_no_stop"] = True
            else:
                kw["rt_stop_atr"] = st_a
            g.append(kw)
    return g


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--window", default="both", choices=["is", "oos", "both"])
    ap.add_argument("--per-theme", type=int, default=1)
    ap.add_argument("--skip-geom", action="store_true")
    ap.add_argument("--selector", default="small")
    a = ap.parse_args()

    OUT.mkdir(parents=True, exist_ok=True)
    wins = ["is", "oos"] if a.window == "both" else [a.window]
    for w in wins:
        days, mkt, hist, plan, regime = load(WIN[w], per_theme=a.per_theme,
                                              selector=a.selector)
        grid = build_grid() + ([] if a.skip_geom else build_geom_grid())
        res = sweep(days, mkt, hist, plan, regime, grid)
        res.sort(key=lambda x: -(x["cagr"] or -99) / max(x["dd"] or 1, 1e-9))
        fp = OUT / f"fast_sweep_{w}.jsonl"
        with fp.open("w", encoding="utf-8") as f:
            for r in res:
                f.write(json.dumps({"ts": datetime.now().isoformat(timespec="seconds"),
                                    "window": w, **r}, ensure_ascii=False) + "\n")
        print(f"\n=== {w.upper()} · {len(res)} 组 · 按 Calmar 排序 Top12 ===")
        print(f"{'配置':46s}{'收益':>9s}{'CAGR':>8s}{'回撤':>7s}{'Calmar':>7s}{'笔数':>5s}")
        for r in res[:12]:
            cal = (r["cagr"] or 0) / max(r["dd"] or 1, 1e-9)
            print(f"{r['cfg']['label']:46s}{(r['ret'] or 0):>+8.2f}%{(r['cagr'] or 0):>+7.2f}%"
                  f"{(r['dd'] or 0):>6.2f}%{cal:>7.2f}{(r['trades'] or 0):>5d}")
        print(f"→ {fp}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
