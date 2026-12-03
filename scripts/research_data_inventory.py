#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Inventory of Tushare/local data actually available to this token."""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import tushare as ts  # noqa: E402
from config.settings import tushare_token  # noqa: E402

OUT = ROOT / "artifacts" / "data_inventory.json"
pro = ts.pro_api(tushare_token())
D = "20261113"
CODE = "000001.SZ"
TESTS = []


def test(name, fn):
    try:
        df = fn()
        n = 0 if df is None else len(df)
        cols = [] if df is None else [str(c) for c in df.columns]
        TESTS.append({"name": name, "ok": True, "rows": n, "cols": cols[:20]})
        print(name, "OK", n, cols[:8])
    except Exception as e:  # noqa: BLE001
        TESTS.append({"name": name, "ok": False, "error": str(e)[:300]})
        print(name, "ERR", str(e)[:150])


def main() -> int:
    test("daily", lambda: pro.daily(trade_date=D))
    test("daily_basic", lambda: pro.daily_basic(trade_date=D, fields="ts_code,turnover_rate,circ_mv,pe,pb"))
    test("moneyflow", lambda: pro.moneyflow(trade_date=D))
    test("stk_limit", lambda: pro.stk_limit(trade_date=D))
    test("suspend_d", lambda: pro.suspend_d(trade_date=D))
    test("limit_list_d", lambda: pro.limit_list_d(trade_date=D, limit_type="U"))
    test("top_list", lambda: pro.top_list(trade_date=D))
    test("top_inst", lambda: pro.top_inst(trade_date=D))
    test("margin_detail", lambda: pro.margin_detail(trade_date=D))
    test("hk_hold", lambda: pro.hk_hold(trade_date=D))
    test("block_trade", lambda: pro.block_trade(trade_date=D))
    test("limit_cpt_list", lambda: pro.limit_cpt_list(trade_date=D))
    test("cyq_perf", lambda: pro.cyq_perf(ts_code=CODE, start_date="20260101", end_date=D))
    test("stk_factor", lambda: pro.stk_factor(ts_code=CODE, start_date="20260101", end_date=D))
    test("fina_indicator", lambda: pro.fina_indicator(ts_code=CODE, start_date="20250101", end_date=D))
    test("income", lambda: pro.income(ts_code=CODE, start_date="20250101", end_date=D))
    test("express", lambda: pro.express(ts_code=CODE, start_date="20250101", end_date=D))
    test("forecast", lambda: pro.forecast(ts_code=CODE, start_date="20250101", end_date=D))
    test("dividend", lambda: pro.dividend(ts_code=CODE))
    test("repurchase", lambda: pro.repurchase(start_date="20260101", end_date=D))
    test("namechange", lambda: pro.namechange(ts_code=CODE))
    test("stock_basic", lambda: pro.stock_basic(exchange="", list_status="L"))
    test("ths_index", lambda: pro.ths_index())
    ths = None
    try:
        ths = pro.ths_index()
    except Exception as e:  # noqa: BLE001
        print("ths_index second call failed", str(e)[:120])
    if ths is not None and len(ths):
        code0 = str(ths.iloc[0]["ts_code"])
        test("ths_daily", lambda: pro.ths_daily(ts_code=code0, start_date="20260101", end_date=D))
        test("ths_member", lambda: pro.ths_member(ts_code=code0))
    test("moneyflow_hsgt", lambda: pro.moneyflow_hsgt(start_date="20260101", end_date=D))
    payload = {"generated_at": datetime.now().isoformat(timespec="seconds"), "date": D, "tests": TESTS}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print("wrote", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
