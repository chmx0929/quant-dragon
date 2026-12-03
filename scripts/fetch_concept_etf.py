#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""概念 → 对应 ETF 映射（同名/近名，取规模最大=近40日成交额最大）。

用途：只保留「有可投资 ETF」的概念，并用 ETF 行情代替概念指数做板块判断。
输出：data/etf/concept_etf.pkl {concept: {code,name,avg_amt}}
"""
from __future__ import annotations
import pickle, re, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
OUT = ROOT / "data" / "etf"

BAD = ("港股", "港", "恒生", "纳斯达克", "标普", "美国", "日经", "德国", "法国", "非银",
       "科创板", "科创", "QDII", "韩", "中韩", "东南亚", "增强", "主动", "联接", "LOF",
       "期货", "债", "货币", "商品", "短融", "城投", "政金")


def norm(s: str) -> str:
    s = re.sub(r"[（(].*?[)）]", "", s)
    s = re.sub(r"[ⅢⅡⅠⅣ]", "", s)
    return s.strip()


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    from scripts.backtest_ab_tx import _pro
    pro = _pro()
    mem = pickle.loads((ROOT / "data" / "backtest" / "cache" / "ths_narrow_739.pkl").read_bytes())
    concepts = [nm for nm, cs in mem.items() if len(cs) >= 50]
    fb = pro.fund_basic(market="E")
    names = [(str(r["ts_code"]), str(r["name"])) for _, r in fb.iterrows()]
    print(f"[concepts] {len(concepts)} 个（成员>=50）；ETF {len(names)} 只", flush=True)
    mapping = {}
    for nm in concepts:
        key = norm(nm)
        if len(key) < 2:
            continue
        cands = [(c, n) for c, n in names
                 if "ETF" in n and not any(b in n for b in BAD) and key in norm(n)]
        if not cands:
            continue
        best = None
        for c, n in cands[:6]:
            try:
                df = pro.fund_daily(ts_code=c, start_date="20260920", end_date="20261201")
                time.sleep(0.06)
            except Exception:  # noqa: BLE001
                continue
            if df is None or len(df) < 15:
                continue
            amt = float(df["amount"].astype(float).mean())
            if best is None or amt > best[0]:
                best = (amt, c, n)
        if best:
            mapping[nm] = {"code": best[1], "name": best[2], "avg_amt": best[0]}
            print(f"  {nm} → {best[2]}（{best[1]}，均额 {best[0]/1e4:.0f} 万）", flush=True)
    (OUT / "concept_etf.pkl").write_bytes(pickle.dumps(mapping))
    print(f"[done] {len(mapping)}/{len(concepts)} 个概念找到 ETF", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
