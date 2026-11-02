#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""构建全市场财务/估值面板，供回测的「基本面门闸」使用（2026-11-03）。

为什么需要预构建
---------------
回测要在**成交那一刻**判断四条件（ROE/净利、经营现金流、PE 三年分位）。
若逐票逐日调接口，量级是几万次调用，不可行。实测本账号可用的批量接口：
  - `daily_basic(trade_date=...)`     → 某日全市场 pe_ttm（5329 行/日）
  - `fina_indicator_vip(period=...)`  → 某报告期全市场 roe（6846 行/期）
  - `income_vip` / `cashflow_vip`     → 同期归母净利 / 经营现金流
⇒ 一次性落两个面板，之后回测全离线。

产物（`data/backtest/cache/`）
  - `pe_panel.pkl`  : {"dates": [...], "codes": [...], "mat": float32[n_days, n_codes]}
                      用矩阵而非 dict-of-dict：1160 日 × 5400 只 ≈ 25MB（dict 约 250MB）
  - `fin_panel.pkl` : {code: [[ann_date, roe, net_profit, ocf], ...]（按 ann_date 升序）}

★ PIT 纪律：财务面板的索引键是 **ann_date**（公告日），不是 end_date（报告期）。
  回测取「ann_date <= 成交日」中最新的那条，才不会用未公告的报表。

用法：python scripts/build_fund_panel.py --start 20220104 --end 20261027
"""
from __future__ import annotations

import argparse
import pickle
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import scripts.backtest_ab_tx as TX          # noqa: E402
from config.settings import resolve_trade_date  # noqa: E402
from quant.backtest import cache as BC       # noqa: E402

CACHE = BC.CACHE_DIR
PE_FILE = CACHE / "pe_panel.pkl"
FIN_FILE = CACHE / "fin_panel.pkl"


def _num(v):
    try:
        f = float(v)
        return None if f != f else f          # NaN -> None
    except (TypeError, ValueError):
        return None


def build_pe(pro, days: list[str]) -> dict:
    """逐交易日落 pe_ttm，最终压成矩阵。"""
    rows: dict[str, dict[str, float]] = {}
    codes: set[str] = set()
    for i, d in enumerate(days, 1):
        try:
            df = pro.daily_basic(trade_date=d, fields="ts_code,pe_ttm")
        except Exception as e:  # noqa: BLE001
            print(f"[panel] pe {d} 失败（{type(e).__name__}），该日置空", file=sys.stderr)
            df = None
        m: dict[str, float] = {}
        for _, r in (df.iterrows() if df is not None and len(df) else []):
            c = str(r.get("ts_code") or "")
            v = _num(r.get("pe_ttm"))
            if c and v is not None:
                m[c] = v
                codes.add(c)
        rows[d] = m
        if i % 100 == 0:
            print(f"[panel] pe {i}/{len(days)}", file=sys.stderr)
    codes_l = sorted(codes)
    idx = {c: j for j, c in enumerate(codes_l)}
    mat = np.full((len(days), len(codes_l)), np.nan, dtype=np.float32)
    for i, d in enumerate(days):
        for c, v in rows[d].items():
            mat[i, idx[c]] = v
    return {"dates": days, "codes": codes_l, "mat": mat}


def build_fin(pro, periods: list[str]) -> dict:
    """按报告期取全市场 ROE / 归母净利 / 经营现金流，按 ann_date 归并为每股记录。"""
    acc: dict[str, dict[str, list]] = {}
    for p in periods:
        try:
            fi = pro.fina_indicator_vip(period=p, fields="ts_code,ann_date,roe")
        except Exception as e:  # noqa: BLE001
            print(f"[panel] fina {p} 失败（{type(e).__name__}）", file=sys.stderr)
            fi = None
        try:
            inc = pro.income_vip(period=p, fields="ts_code,ann_date,n_income_attr_p")
        except Exception as e:  # noqa: BLE001
            print(f"[panel] income {p} 失败（{type(e).__name__}）", file=sys.stderr)
            inc = None
        try:
            cf = pro.cashflow_vip(period=p, fields="ts_code,ann_date,n_cashflow_act")
        except Exception as e:  # noqa: BLE001
            print(f"[panel] cashflow {p} 失败（{type(e).__name__}）", file=sys.stderr)
            cf = None
        for df, k in ((fi, "roe"), (inc, "np"), (cf, "ocf")):
            for _, r in (df.iterrows() if df is not None and len(df) else []):
                c = str(r.get("ts_code") or "")
                ann = str(r.get("ann_date") or "")
                if not c or not ann or ann == "None":
                    continue
                rec = acc.setdefault(c, {}).setdefault(ann, {"roe": None, "np": None, "ocf": None})
                rec[k] = _num(r.get({"roe": "roe", "np": "n_income_attr_p",
                                     "ocf": "n_cashflow_act"}[k]))
        print(f"[panel] fin {p} 完成", file=sys.stderr)
    out: dict[str, list] = {}
    for c, byann in acc.items():
        out[c] = [[ann, v["roe"], v["np"], v["ocf"]] for ann, v in sorted(byann.items())]
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="构建财务/PE 面板")
    # ★ 纪律 13：不得硬编码日期默认值。end 取最近已完成交易日，
    #   start 由 end 反推 4 年（覆盖 PE 三年窗口 + 年报公告滞后余量）。
    ap.add_argument("--start", default=None)
    ap.add_argument("--end", default=None)
    ap.add_argument("--skip-pe", action="store_true")
    ap.add_argument("--skip-fin", action="store_true")
    a = ap.parse_args()
    if a.end is None:
        a.end, _ = resolve_trade_date(None)
    if a.start is None:
        a.start = f"{int(str(a.end)[:4]) - 4}0104"

    pro = TX._pro()
    cal = pro.trade_cal(exchange="SSE", start_date=a.start, end_date=a.end)
    days = sorted(str(d) for d in cal[cal["is_open"] == 1]["cal_date"])
    print(f"[panel] 交易日 {len(days)} 天（{days[0]}~{days[-1]}）", file=sys.stderr)

    CACHE.mkdir(parents=True, exist_ok=True)
    if not a.skip_pe:
        panel = build_pe(pro, days)
        with PE_FILE.open("wb") as fh:
            pickle.dump(panel, fh)
        print(f"[panel] → {PE_FILE}（{len(panel['codes'])} 只 × {len(days)} 日，"
              f"{panel['mat'].nbytes/1e6:.0f} MB）", file=sys.stderr)
    if not a.skip_fin:
        periods = [f"{y}{md}" for y in range(2023, 2027) for md in ("0331", "0630", "0930", "1231")]
        periods = [p for p in periods if p <= days[-1]]
        fin = build_fin(pro, periods)
        with FIN_FILE.open("wb") as fh:
            pickle.dump(fin, fh)
        print(f"[panel] → {FIN_FILE}（{len(fin)} 只票 / {len(periods)} 期）", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
