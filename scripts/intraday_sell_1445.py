#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""14:45 盘中预警研究工具，未列入 P01 当前任务清单。

以实时报价、成交额进度和已缓存日线估算可用的盘中条件，调用 v7_exit.decide。
未重建完整持仓轨迹与收盘趋势信息，不能据此覆盖收盘卖点。上证 MA7 用于判断情绪暂缓。
默认写 reports/sell_v7_1445.json。有触发时通过已配置渠道推送，--no-push 可关闭推送。
"""
from __future__ import annotations
import argparse, json, pickle, sys
from datetime import datetime
from pathlib import Path
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from config import v7 as V7  # noqa: E402
from engine.v7_exit import decide, prior_stock_ma, quote_price
from engine.v7_index import load_sse
from scripts.check_sell_v7 import intraday_sector_inputs, intraday_stock_state

POS = ROOT / "data" / "live" / "v7_positions.json"
CACHE = ROOT / "data" / "backtest" / "cache" / "marketx_live.pkl"
ETF_PKL = ROOT / "data" / "etf" / "industry_etf.pkl"
IND = ROOT / "research" / "selection_lab" / "industry_map.pkl"
OUT = ROOT / "reports" / "sell_v7_1445.json"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default="", help="数据日（默认今日）")
    ap.add_argument("--no-push", action="store_true")
    ap.add_argument("--positions", default=str(POS), help="持仓台账路径（测试用）")
    ap.add_argument("--out", default=str(OUT), help="输出路径（测试用）")
    a = ap.parse_args()
    now = datetime.now()
    today = a.date or now.strftime("%Y%m%d")
    frac = 0.9375  # 14:45：已交易 225/240 分钟（线性近似）
    res = {"date": today, "time": now.strftime("%H:%M:%S"), "positions": [], "sells": [],
           "excluded_rule": "上证跌破 MA7 只披露，不触发卖出", "note": ""}
    if not Path(a.positions).exists():
        res["note"] = "无持仓台账"
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
        print("[14:45] 无持仓台账，跳过")
        return 0
    pos = json.loads(Path(a.positions).read_text(encoding="utf-8")).get("positions", [])
    pos = [p for p in pos if str(p.get("entry_date") or p.get("date") or "") <= today]
    if not pos:
        res["note"] = "本判定日无持仓"
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
        print("[14:45] 本判定日无持仓，跳过")
        return 0
    mkt = {str(k): v for k, v in pickle.loads(CACHE.read_bytes()).items()}
    prior_days = sorted(d for d in mkt if d < today)
    etf = pickle.loads(ETF_PKL.read_bytes())
    ind = pickle.loads(IND.read_bytes())
    # 取实时行情：持仓股 + 其板块 ETF
    codes = [p["code"] for p in pos]
    secs = {p["code"]: (ind.get(p["code"]) or p.get("sector") or "") for p in pos}
    etf_codes = [etf[s]["code"] for s in set(secs.values()) if s in etf and etf[s].get("code")]
    try:
        from datahub.realtime import fetch_quotes
        q, _ = fetch_quotes(sorted(set(codes + etf_codes + ["000001.SH"])))
        q = {code: bar for code, bar in q.items() if str(bar.get("quote_ts") or "")[:8] == today}
    except Exception as e:  # noqa: BLE001
        print(f"[14:45] 实时行情失败：{e}", file=sys.stderr)
        return 3
    sse_price = quote_price(q.get("000001.SH"), "price")
    market_above = None
    if np.isfinite(sse_price):
        closes, _, _ = load_sse(prior_days[-V7.EXIT_MA_WINDOW:], allow_tushare=False)
        sse_ma = prior_stock_ma(closes, V7.EXIT_MA_WINDOW)
        if sse_ma is not None and sse_price >= sse_ma:
            market_above = True  # 本工具仅用指数判断情绪抑制，不发布大盘清仓信号。
    sent_file = ROOT / "data/sentiment/series.pkl"
    sent = pickle.loads(sent_file.read_bytes()) if sent_file.exists() else {}
    lag = int(V7.SENT_LAG)
    sent_day = today if lag == 0 else (prior_days[-lag] if len(prior_days) >= lag else None)
    refs = prior_days[-max(V7.STOCK_EXIT_MA, V7.EXIT_MA_WINDOW, 5):]
    res.update(rule_profile=V7.RULE_PROFILE, rule_effective_date=V7.RULE_EFFECTIVE_DATE)
    for p in pos:
        c = p["code"]
        sector = secs[c]
        e = etf.get(sector) or {}
        history = [(mkt[d] or {}).get(c) or {} for d in refs]
        state = intraday_stock_state(history, q.get(c), fraction=frac)
        state.code, state.sector = c, sector
        state.sec_ret, state.sec_weak, state.sec_dump = intraday_sector_inputs(
            e, q.get(e.get("code")), today, fraction=frac, allow_day_close=False)
        state.entry = p.get("entry") or p.get("entry_px")
        state.stop_loss_pct = V7.EXEC_STOP_LOSS
        state.sent_score, state.market_ok = sent.get(sent_day), market_above
        decision = decide(state)
        triggers = decision["action"] == "sell"
        rec = {"code": c, "name": p.get("name") or c, "sector": sector,
               "rules": decision["reasons"], "exit_rules": decision["exit_rules"],
               "stock_exit_ma_period": state.stock_exit_ma_period, "stock_exit_ma": state.stock_exit_ma,
               "action": "sell_1445" if triggers else "hold",
               "t1_locked": str(p.get("entry_date") or p.get("date") or "") == today,
               "price": round(state.close, 2) if np.isfinite(state.close) else None,
               "pct": round(state.pct, 2) if state.pct is not None else None}
        if not e:
            rec["sector_note"] = "没有行业 ETF 盘口，未评估盘中行业卖点"
        if state.sec_ret is not None:
            rec["sector_pct"] = round(state.sec_ret * 100, 2)
        if triggers:
            res["sells"].append(c)
        res["positions"].append(rec)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[14:45] 持仓 {len(res['positions'])} 只，触发 {len(res['sells'])} 只" + (f"：{res['sells']}" if res["sells"] else ""))
    if res["sells"] and not a.no_push:
        try:
            from quant.notify import load_config, send_report
            cfg = load_config()
            lines = [f"【14:45 盘中卖点】{today}"]
            for r in res["positions"]:
                if r["action"] == "sell_1445":
                    lines.append(f"- {r['name']}（{r['code']}）{'；'.join(r['rules'])}，盘中价 {r['price']}，待收盘确认")
            lines.append("正式卖点按收盘数据确认，最早在次一可成交开盘执行。")
            send_report(f"14:45 盘中卖点（{len(res['sells'])} 只）", chr(10).join(lines), cfg, today)
        except Exception as e:  # noqa: BLE001
            print(f"[14:45] 推送失败：{e}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())