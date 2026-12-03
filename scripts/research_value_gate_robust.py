#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""价值族择时闸门稳健性：把 MA 窗口换成 20/40/60/80/120，看结论是否只在 MA60 成立。

用途：防止「6 个变体里挑出最好的那个」式过拟合。如果只有 MA60 好看、邻近窗口不行，
就说明是噪声；如果 40/60/80/120 都正、且分年结构一致，才算稳健。

口径：价值族 top5 + 闸门日（上证收盘 > MA_W）+ 同行业 1 只 + 20 日持有 + 3 仓 + 真实费用。
输出：data/backtest/value_gate_robust.json
"""
from __future__ import annotations

import json
import pickle
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from quant.backtest.short_horizon import ShortConfig, simulate  # noqa: E402
from quant.screen.pit_fund import PitFund  # noqa: E402
from scripts.backtest_schemes import CACHE  # noqa: E402
from scripts.research_value_filters import build_rich_signals  # noqa: E402

HOLD = 20
WINDOWS = (20, 40, 60, 80, 120)
OUT = ROOT / "data" / "backtest" / "value_gate_robust.json"
IDX = {}


def ma_map(idx, n):
    ds = sorted(idx)
    out = {}
    for i, d in enumerate(ds):
        if i >= n - 1:
            out[d] = sum(idx[x] for x in ds[i - n + 1:i + 1]) / n
    return out


def main():
    global IDX
    mkt_path = sorted(CACHE.glob("marketx_20220104_*.pkl"))[-1]
    mkt = pickle.loads(mkt_path.read_bytes())
    days = sorted(d for d in mkt if d >= "20240102")
    meta = pickle.loads((CACHE / "pit_stock_meta.pkl").read_bytes())["stocks"]
    IDX = pickle.loads(next(CACHE.glob("index_000001SH_*.pkl")).read_bytes())
    pit = PitFund()
    rich = build_rich_signals(days, mkt, meta, pit)
    if not rich:
        print("no signals", file=sys.stderr)
        return 2
    start = min(rich)
    window = [days[start], days[-1]]
    rows = []
    for w in (0,) + WINDOWS:
        if w == 0:
            sig = {i: [{k: r[k] for k in ("code", "theme", "signal_date", "amount_yuan")}
                       for r in rs] for i, rs in rich.items()}
            label = "no gate"
        else:
            ma = ma_map(IDX, w)
            sig = {}
            for i, rs in rich.items():
                day = rs[0]["signal_date"]
                if day in IDX and day in ma and IDX[day] > ma[day]:
                    sig[i] = [{k: r[k] for k in ("code", "theme", "signal_date", "amount_yuan")}
                              for r in rs]
            label = "MA" + str(w)
        if not sig:
            rows.append({"gate": label, "ok": False})
            continue
        cfg = ShortConfig(hold_days=HOLD, capital=1000000, max_positions=3, per_theme=1,
                          stop_pct=0, exit_mode="open")
        res = simulate(days, mkt, sig, cfg, start=min(sig), end=len(days))
        yrs = {}
        for y in sorted({days[j][:4] for j in range(min(sig), len(days))}):
            idxs = [j for j in range(min(sig), len(days)) if days[j][:4] == y]
            if len(idxs) > HOLD + 2:
                rr = simulate(days, mkt, sig, cfg, start=idxs[0], end=idxs[-1] + 1)
                yrs[y] = rr["return_pct"]
        rows.append({"gate": label, "ok": True, "total_pct": res["return_pct"],
                     "mdd_pct": res["max_drawdown_pct"], "win_pct": res["win_pct"],
                     "mean_trade_pct": res["mean_trade_pct"], "n_trades": res["n_trades"],
                     "n_days": len(sig), "by_year": yrs})
    out = {"generated_at": datetime.now().isoformat(timespec="seconds"),
           "market": mkt_path.name, "window": window, "hold": HOLD,
           "rule": "价值族 top5 + 上证>MA_W + 同行业1只；20 日持有；3 仓；真实费用",
           "gates": rows}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print("窗口", window[0], "~", window[1])
    print("%-9s %8s %8s %6s %8s %5s  %s" % ("闸门", "累计%", "回撤%", "胜率", "均笔%", "笔数", "分年"))
    for r in rows:
        if not r.get("ok"):
            print(r["gate"], "no signals")
            continue
        yrs = " ".join("%s:%+.1f%%" % (y, v) for y, v in r["by_year"].items())
        print("%-9s %8.2f %8.2f %6s %8s %5d  %s" % (
              r["gate"], r["total_pct"], r["mdd_pct"], r["win_pct"],
              r["mean_trade_pct"], r["n_trades"], yrs))
    print("OK", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())