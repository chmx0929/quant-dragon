#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""价值族过滤条件试验：低波 / 中盘 / 大盘趋势闸门，各配 20 日持有（2026-11-16）。

背景
----
风格归因（research_value_style.py）结论：3,187 个价值信号，20 日平均超额 -1.46%、胜率 38.4%；
分市值/波动/行业都没有稳定正超额，只有「低波」桶最不坏（-0.47%）。

本脚本把可检验的过滤条件逐一接到同一条信号上，看是否能把「负超额」修成「稳定正超额」：
  base     不过滤（对照）
  lowvol   只保留 20 日波动处于全样本最低四分位的票
  midcap   只保留流通市值 300-1000 亿
  mktup    只在大盘（上证）站上 MA60 时交易
  lowvol_mktup  低波 + 大盘趋势，双闸门
每个变体都用 20 日持有（T+1 开盘买、第 20 日开盘卖、真实费用、3 仓等权）。

输出：data/backtest/value_filter_sweep.json
"""
from __future__ import annotations

import json
import math
import pickle
import statistics
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from quant.backtest.short_horizon import ShortConfig, simulate  # noqa: E402
from quant.screen.masters import (family_score, industry_momentum,  # noqa: E402
                                  percentile_map, score_masters)
from quant.screen.pit_fund import PitFund  # noqa: E402
from scripts.backtest_schemes import CACHE, hist, is_main, is_st, num  # noqa: E402

START_DATE = "20240102"
HOLD = 20
TOP_N = 5
OUT = ROOT / "data" / "backtest" / "value_filter_sweep.json"
IDX = {}
MA60 = {}


def _idx_mdd(d0, d1):
    if not d0 or not d1:
        return None
    vals = [IDX[d] for d in sorted(IDX) if d0 <= d <= d1]
    peak, mdd = 0.0, 0.0
    for v in vals:
        peak = max(peak, v)
        if peak > 0:
            mdd = min(mdd, v / peak - 1)
    return round(-100 * mdd, 2)


def _ma_map(idx):
    dates = sorted(idx)
    out = {}
    for i, d in enumerate(dates):
        if i >= 59:
            win = [idx[x] for x in dates[i - 59:i + 1]]
            out[d] = sum(win) / len(win)
    return out


FAMILY = "value"


def build_rich_signals(days, mkt, meta, pit):
    signals = {}
    for i, day in enumerate(days):
        if i < 21 or i + HOLD + 1 >= len(days):
            continue
        feats = {}
        for code, q in mkt[day].items():
            if not is_main(code):
                continue
            name = str((meta.get(code) or {}).get("name") or "")
            if is_st(name):
                continue
            cl, am = hist(mkt, days, code, i)
            feats[code] = (q, cl, am)
        if not feats:
            continue
        moms = {c: (cl[-1] / cl[-21] - 1) for c, (q, cl, am) in feats.items()
                if len(cl) >= 21 and cl[-21]}
        pm = percentile_map(moms)
        ind_of = {c: str((meta.get(c) or {}).get("industry") or "") for c in feats}
        ind_mom = industry_momentum(moms, ind_of)
        qs = [f[0] for f in feats.values()]
        n = len(qs) or 1
        mctx = {"limit_up": sum(1 for x in qs if num(x.get("pct_chg")) >= 9.8),
                "up_ratio": sum(1 for x in qs if num(x.get("pct_chg")) > 0) / n}
        fund = pit.snapshot_with_pct(day)
        cand = []
        for code, (q, cl, am) in feats.items():
            r = score_masters(q, cl, am, mom20_pct=pm.get(code),
                              industry_mom=ind_mom.get(ind_of.get(code)),
                              market_ctx=mctx, fund=fund.get(code))
            if not r:
                continue
            fr = family_score(r["detail"], FAMILY)
            if fr:
                cand.append((fr["score"], code))
        if not cand:
            continue
        cand.sort(key=lambda x: -x[0])
        rows = []
        for score, code in cand[:TOP_N]:
            q, cl, am = feats[code]
            rs = [cl[k] / cl[k - 1] - 1 for k in range(1, len(cl)) if cl[k - 1]]
            mu = statistics.fmean(rs) if rs else 0.0
            vol = math.sqrt(sum((r0 - mu) ** 2 for r0 in rs) / len(rs)) if len(rs) > 5 else None
            rows.append({"code": code,
                         "theme": ind_of.get(code) or code,
                         "signal_date": day,
                         "amount_yuan": num(q.get("amount")) * 1000,
                         "vol20": vol,
                         "circ_yi": num(q.get("circ_mv")) / 1e4})
        signals[i] = rows
    return signals

def _lowvol_cut(signals):
    vals = sorted(r["vol20"] for rows in signals.values() for r in rows if r["vol20"] is not None)
    return vals[int(len(vals) * 0.25)] if vals else None


def apply_filter(signals, name, cut):
    out = {}
    for i, rows in signals.items():
        day = rows[0]["signal_date"]
        if "mktup" in name and not (day in IDX and day in MA60 and IDX[day] > MA60[day]):
            continue
        keep = []
        for r in rows:
            if name in ("lowvol", "lowvol_mktup"):
                if r["vol20"] is None or r["vol20"] > cut:
                    continue
            if name == "midcap" and not (300 <= r["circ_yi"] < 1000):
                continue
            keep.append({k: r[k] for k in ("code", "theme", "signal_date", "amount_yuan")})
        if keep:
            out[i] = keep
    return out


def main():
    global IDX, MA60, FAMILY
    if len(sys.argv) > 1:
        FAMILY = sys.argv[1]
    global OUT
    if FAMILY != "value":
        OUT = ROOT / "data" / "backtest" / f"filter_sweep_{FAMILY}.json"
    mkt_path = sorted(CACHE.glob("marketx_20220104_*.pkl"))[-1]
    mkt = pickle.loads(mkt_path.read_bytes())
    days = sorted(d for d in mkt if d >= START_DATE)
    meta = pickle.loads((CACHE / "pit_stock_meta.pkl").read_bytes())["stocks"]
    IDX = pickle.loads(next(CACHE.glob("index_000001SH_*.pkl")).read_bytes())
    MA60 = _ma_map(IDX)
    pit = PitFund()
    rich = build_rich_signals(days, mkt, meta, pit)
    if not rich:
        print("no signals", file=sys.stderr)
        return 2
    cut = _lowvol_cut(rich)
    variants = [("base", "不过滤", 10), ("lowvol", "仅低波", 10), ("midcap", "仅中盘", 10),
                ("mktup", "仅大盘 MA60 之上", 10), ("lowvol_mktup", "低波 + MA60", 10),
                ("mktup_1per", "MA60 + 同行业1只", 1)]
    if FAMILY != "value":
        variants = [("base", "不过滤", 10), ("mktup", "仅大盘 MA60 之上", 10),
                    ("mktup_1per", "MA60 + 同行业1只", 1)]
    start = min(rich)
    window = [days[start], days[-1]]
    bench = None
    d0 = next((d for d in sorted(IDX) if d >= window[0]), None)
    d1 = max((d for d in IDX if d <= window[1]), default=None)
    if d0 and d1 and d0 < d1:
        bench = round((IDX[d1] / IDX[d0] - 1) * 100, 2)
    rows = []
    for key, label, per_theme in variants:
        gate_key = "mktup" if key == "mktup_1per" else key
        sig = rich if key == "base" else apply_filter(rich, gate_key, cut)
        if not sig:
            rows.append({"key": key, "label": label, "ok": False, "reason": "no signals"})
            continue
        cfg = ShortConfig(hold_days=HOLD, capital=1000000, max_positions=3, per_theme=per_theme,
                          stop_pct=0, exit_mode="open")
        res = simulate(days, mkt, sig, cfg, start=min(sig), end=len(days))
        yrs = {}
        for y in sorted({days[j][:4] for j in range(min(sig), len(days))}):
            idxs = [j for j in range(min(sig), len(days)) if days[j][:4] == y]
            if len(idxs) > HOLD + 2:
                rr = simulate(days, mkt, sig, cfg, start=idxs[0], end=idxs[-1] + 1)
                yrs[y] = {"total_pct": rr["return_pct"], "n_trades": rr["n_trades"]}
        rows.append({"key": key, "label": label, "ok": True,
                     "n_signal_days": len(sig),
                     "total_pct": res["return_pct"], "mdd_pct": res["max_drawdown_pct"],
                     "win_pct": res["win_pct"], "mean_trade_pct": res["mean_trade_pct"],
                     "n_trades": res["n_trades"], "unresolved": res["unresolved_positions"],
                     "by_year": yrs})
    out = {"generated_at": datetime.now().isoformat(timespec="seconds"),
           "market": mkt_path.name, "window": window, "hold": HOLD,
           "benchmark_sh_pct": bench,
           "benchmark_mdd_pct": _idx_mdd(d0, d1),
           "lowvol_cut": (round(cut, 5) if cut else None),
           "variants": rows}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print("窗口", window[0], "~", window[1], "| 上证", bench, "% | 低波阈值", cut)
    print("%-14s %-16s %8s %8s %6s %8s %5s  %s" % ("变体", "说明", "累计%", "回撤%", "胜率", "均笔%", "笔数", "分年"))
    for r in rows:
        if not r.get("ok"):
            print("%-14s %-16s  no signals" % (r["key"], r["label"]))
            continue
        yrs = " ".join("%s:%+.1f%%" % (y, v["total_pct"]) for y, v in r["by_year"].items())
        print("%-14s %-16s %8.2f %8.2f %6s %8s %5d  %s" % (
              r["key"], r["label"], r["total_pct"], r["mdd_pct"], r["win_pct"],
              r["mean_trade_pct"], r["n_trades"], yrs))
    print("OK", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())