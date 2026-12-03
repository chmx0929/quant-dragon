# -*- coding: utf-8 -*-
"""Tushare 高价值数据补拉（VIP 到期前，2026-12-03）。

覆盖四类尚未落盘、且对策略/研究有价值的数据：
  1. 跌停池 D        data/limit/limit_list_d.pkl      （补齐 U/Z 之外的 D）
  2. 概念成员（PIT） data/ths/ths_member.pkl          （解决概念层前视，最关键）
  3. 龙虎榜          data/alt/top_list.pkl            （游资/机构席位）
  4. ETF 复权因子    data/etf/fund_adj.pkl            （ETF 前复权）

全部断点续跑；用法：python scripts/backfill_extra.py [--only d|member|top|fundadj]
"""
from __future__ import annotations
import argparse, pickle, sys, time
from pathlib import Path

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))


def _days() -> list[str]:
    mkt = pickle.loads(sorted((ROOT / "data" / "backtest" / "cache").glob("marketx_20220104_*.pkl"))[-1].read_bytes())
    return sorted(str(k) for k in mkt)


def do_limit_d(pro) -> None:
    out = ROOT / "data" / "limit" / "limit_list_d.pkl"
    days = _days()
    data = pickle.loads(out.read_bytes()) if out.exists() else {}
    todo = [d for d in days if d not in data]
    print(f"[跌停池] 待拉 {len(todo)}", flush=True)
    out.parent.mkdir(parents=True, exist_ok=True)
    for n, d in enumerate(todo, 1):
        try:
            df = pro.limit_list_d(trade_date=d, limit_type="D")
            data[d] = [] if df is None else [{"ts_code": str(r["ts_code"]), "name": str(r.get("name") or "")}
                                              for _, r in df.iterrows()]
        except Exception:  # noqa: BLE001
            continue
        if n % 100 == 0:
            out.write_bytes(pickle.dumps(data)); print(f"  {n}/{len(todo)}", flush=True)
        time.sleep(0.05)
    out.write_bytes(pickle.dumps(data))
    print(f"[跌停池] 完成 {len(data)} 天", flush=True)


def do_member(pro) -> None:
    """概念成员表（同花顺全部概念 × 当前成员）+ 各概念指数日线元信息。"""
    out = ROOT / "data" / "ths" / "ths_member.pkl"
    idx = pro.ths_index()
    codes = sorted({str(r["ts_code"]) for _, r in idx.iterrows()})
    print(f"[概念成员] 概念数 {len(codes)}", flush=True)
    data = {}
    for n, code in enumerate(codes, 1):
        try:
            df = pro.ths_member(ts_code=code)
            if df is not None and len(df):
                data[code] = [str(r["con_code"]) for _, r in df.iterrows()
                              if str(r.get("con_code", "")).endswith((".SZ", ".SH"))]
        except Exception:  # noqa: BLE001
            continue
        if n % 50 == 0:
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(pickle.dumps(data)); print(f"  {n}/{len(codes)}", flush=True)
        time.sleep(0.12)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(pickle.dumps(data))
    print(f"[概念成员] 完成 {len(data)} 个概念", flush=True)


def do_top_list(pro) -> None:
    out = ROOT / "data" / "alt" / "top_list.pkl"
    days = _days()
    data = pickle.loads(out.read_bytes()) if out.exists() else {}
    todo = [d for d in days if d not in data]
    print(f"[龙虎榜] 待拉 {len(todo)}", flush=True)
    out.parent.mkdir(parents=True, exist_ok=True)
    for n, d in enumerate(todo, 1):
        try:
            df = pro.top_list(trade_date=d)
            data[d] = [] if df is None else [{"ts_code": str(r["ts_code"]), "reason": str(r.get("reason") or ""),
                                              "net": float(r.get("net_amount") or 0)} for _, r in df.iterrows()]
        except Exception:  # noqa: BLE001
            continue
        if n % 100 == 0:
            out.write_bytes(pickle.dumps(data)); print(f"  {n}/{len(todo)}", flush=True)
        time.sleep(0.08)
    out.write_bytes(pickle.dumps(data))
    print(f"[龙虎榜] 完成 {len(data)} 天", flush=True)


def do_fund_adj(pro) -> None:
    out = ROOT / "data" / "etf" / "fund_adj.pkl"
    etf = pickle.loads((ROOT / "data" / "etf" / "industry_etf.pkl").read_bytes())
    codes = sorted({v["code"] for v in etf.values() if v.get("code")})
    data = {}
    for n, c in enumerate(codes, 1):
        try:
            df = pro.fund_adj(ts_code=c, start_date="20220101", end_date="20261231")
            if df is not None and len(df):
                data[c] = {str(r["trade_date"]): float(r["adj_factor"]) for _, r in df.iterrows()}
        except Exception:  # noqa: BLE001
            continue
        time.sleep(0.12)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(pickle.dumps(data))
    print(f"[ETF复权] 完成 {len(data)}/{len(codes)}", flush=True)



def do_moneyflow(pro) -> None:
    """个股资金流（只存关键字段：净流入额、大单/超大单净额）。"""
    out = ROOT / "data" / "alt" / "moneyflow.pkl"
    days = _days()
    data = pickle.loads(out.read_bytes()) if out.exists() else {}
    todo = [d for d in days if d not in data]
    print(f"[资金流] 待拉 {len(todo)}", flush=True)
    out.parent.mkdir(parents=True, exist_ok=True)
    for n, d in enumerate(todo, 1):
        try:
            df = pro.moneyflow(trade_date=d)
        except Exception:  # noqa: BLE001
            continue
        if df is None or not len(df):
            data[d] = {}
            continue
        rec = {}
        for _, r in df.iterrows():
            try:
                rec[str(r["ts_code"])] = {
                    "net": round(float(r.get("net_mf_amount") or 0), 1),      # 净流入（万元）
                    "elg": round(float(r.get("buy_elg_amount") or 0) - float(r.get("sell_elg_amount") or 0), 1),
                    "lg": round(float(r.get("buy_lg_amount") or 0) - float(r.get("sell_lg_amount") or 0), 1),
                }
            except (TypeError, ValueError):
                continue
        data[d] = rec
        if n % 50 == 0:
            out.write_bytes(pickle.dumps(data))
            print(f"  {n}/{len(todo)}", flush=True)
        time.sleep(0.06)
    out.write_bytes(pickle.dumps(data))
    print(f"[资金流] 完成 {len(data)} 天", flush=True)

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    a = ap.parse_args()
    from scripts.backtest_ab_tx import _pro
    pro = _pro()
    todo = a.only.split(",") if a.only else ["d", "member", "top", "fundadj", "moneyflow"]
    for t in todo:
        if t == "d":
            do_limit_d(pro)
        elif t == "member":
            do_member(pro)
        elif t == "top":
            do_top_list(pro)
        elif t == "fundadj":
            do_fund_adj(pro)
        elif t == "moneyflow":
            do_moneyflow(pro)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
