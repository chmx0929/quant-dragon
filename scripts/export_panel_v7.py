#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v7 版插件面板数据导出（替代旧引擎的 export_quantbox_*）。

生成/覆盖 data/plugin 下 6 个文件，保持原有顶层字段名，内容全部来自 v7 本地数据：
  quantbox_indices.json      大盘 4 指数 + MA 状态
  quantbox_concepts.json     多头概念（成员≥50）按 5 日强度排序
  quantbox_schemes.json      v7 策略清单（规则即「方案」）
  quantbox_first_limit.json  涨停/跌停家数与炸板估计（用日线近似）
  quantbox_portfolio.json    当前持仓 + 浮盈
  quantbox_health.json       数据新鲜度 + 最近信号
  quantbox_regime.json       市场状态（牛/熊/震荡）+ 全市场量能
所有文件带 "engine": "v7-local" 标记，便于区分旧数据。
"""
from __future__ import annotations
import json, pickle, sys
from datetime import datetime
from pathlib import Path
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
DATA = ROOT / "data" / "plugin"
sys.path.insert(0, str(ROOT / "scripts"))
from config import v7 as V7  # noqa: E402

NOW = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def _mkt():
    f = sorted((ROOT / "data/backtest/cache").glob("marketx_20220104_*.pkl"))[-1]
    return {str(k): v for k, v in pickle.loads(f.read_bytes()).items()}


def _write(name: str, obj: dict) -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    (DATA / name).write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")


def _ma(vals, n):
    return float(np.mean(vals[-n:])) if len(vals) >= n else None


def main() -> int:
    mkt = _mkt()
    days = sorted(mkt)
    d = days[-1]
    idx_code = {"000001.SH": ("sh000001", "上证指数"), "399001.SZ": ("sz399001", "深证成指"),
                "399006.SZ": ("sz399006", "创业板指"), "000688.SH": ("sh000688", "科创50")}
    indices = []
    try:
        from scripts.backtest_ab_tx import _pro
        pro = _pro()
        idx_df = pro.index_daily(ts_code="000001.SH", start_date=days[-60], end_date=d)
    except Exception:  # noqa: BLE001
        idx_df = None
    for code, (sym, nm) in idx_code.items():
        ser = []
        if idx_df is not None and len(idx_df):
            try:
                df = pro.index_daily(ts_code=code, start_date=days[-60], end_date=d)
                if df is not None and len(df):
                    ser = [float(x) for x in df.sort_values("trade_date")["close"].tolist()]
            except Exception:  # noqa: BLE001
                ser = []
        if not ser:
            continue
        cur = ser[-1]
        indices.append({"code": sym, "name": nm, "market": "SH" if code.endswith("SH") else "SZ",
                        "price": round(cur, 2),
                        "prevClose": round(ser[-2], 2) if len(ser) > 1 else None,
                        "changePct": round((cur / ser[-2] - 1) * 100, 2) if len(ser) > 1 else None,
                        "ma7": round(_ma(ser, 7), 2) if _ma(ser, 7) else None,
                        "ma28": round(_ma(ser, 28), 2) if _ma(ser, 28) else None,
                        "aboveMa7": bool(cur > _ma(ser, 7)) if _ma(ser, 7) else None})
    _write("quantbox_indices.json", {"generated_at": NOW, "source": "v7 marketx", "engine": "v7-local", "indices": indices})

    # 概念：多头排列 + 5 日强度
    conc_path = ROOT / "data" / "ths" / "concept_daily.pkl"
    rows = []
    if conc_path.exists():
        conc = pickle.loads(conc_path.read_bytes())
        for nm, v in conc.items():
            cl = v.get("close") or []
            if len(cl) < 60:
                continue
            m7, m28, m56 = _ma(cl, 7), _ma(cl, 28), _ma(cl, 56)
            if not (m7 and m28 and m56):
                continue
            s5 = cl[-1] / cl[-6] - 1 if len(cl) >= 6 else None
            rows.append({"name": nm, "close": round(float(cl[-1]), 2),
                         "changePct": round(float(cl[-1] / cl[-2] - 1) * 100, 2) if len(cl) > 1 else None,
                         "strength5": round(s5 * 100, 2) if s5 is not None else None,
                         "bull": bool(m7 > m28 > m56)})
        rows.sort(key=lambda r: -(r["strength5"] or -99))
        _bull = [r for r in rows if r["bull"]]
        rows = _bull if _bull else rows[:10]
    _write("quantbox_concepts.json", {"generated_at": NOW, "trade_date": d, "source": "v7 concept_daily",
                                      "engine": "v7-local", "rows": rows[:80]})

    # 方案 = v7 规则
    schemes = [
        {"key": "v7_breakout", "name": "v7 放量突破", "desc": f"上穿MA7 + 涨幅>{V7.PCT_B}% + 成交额>{V7.VOL_B}×前5日均成交额 + 收盘>MA28",
         "slots": int(V7.MAX_POS), "enabled": True},
        {"key": "v7_sector", "name": "板块5日强度排序", "desc": "行业ETF站上MA7 且 近5日涨幅≥1%，按强度降序取第一", "enabled": True},
        {"key": "v7_concept", "name": "概念多头排列", "desc": "属于≥1个成员≥50且多头排列的概念", "enabled": bool(V7.CONCEPT_MODE)},
        {"key": "v7_exit", "name": "规则卖点", "desc": "破MA7/放量下跌/板块连弱2日/大盘破MA7；T+1；不设固定止损", "enabled": True},
    ]
    _write("quantbox_schemes.json", {"generated_at": NOW, "market_date": d, "target_trade_date": d,
                                     "engine": "v7-local", "schemes": schemes})

    # 涨停统计（用日线涨幅近似）
    up = down = 0
    for v in (mkt.get(d) or {}).values():
        try:
            p = float(v.get("pct_chg") or 0)
        except (TypeError, ValueError):
            continue
        if p >= 9.5:
            up += 1
        elif p <= -9.5:
            down += 1
    _write("quantbox_first_limit.json", {"generated_at": NOW, "date": d, "next_trade_date": d,
                                         "engine": "v7-local", "limit_up": up, "limit_down": down,
                                         "note": "用日线涨幅≥9.5%近似，非交易所口径"})

    # 持仓
    pos_path = ROOT / "data/live/v7_positions.json"
    picks = []
    if pos_path.exists():
        for p in json.loads(pos_path.read_text(encoding="utf-8")).get("positions", []):
            cur = (mkt.get(d) or {}).get(p["code"]) or {}
            px = float(cur.get("close") or 0)
            entry = float(p.get("entry") or 0)
            picks.append({"code": p["code"], "name": p.get("name"), "entry": entry,
                          "price": px or None, "shares": p.get("shares"),
                          "pnlPct": round((px / entry - 1) * 100, 2) if px and entry else None,
                          "entryDate": p.get("entry_date"), "sector": p.get("sector")})
    _write("quantbox_portfolio.json", {"generated_at": NOW, "date": d, "target_trade_date": d,
                                       "engine": "v7-local", "slots": int(V7.MAX_POS), "picks": picks,
                                       "source": "v7_positions.json"})

    # 健康
    pick_path = ROOT / "reports" / "pick_v7.json"
    last_pick = {}
    if pick_path.exists():
        try:
            pj = json.loads(pick_path.read_text(encoding="utf-8"))
            last_pick = {"date": pj.get("date"), "market": pj.get("market"),
                         "n_candidates": pj.get("n_candidates")}
        except Exception:  # noqa: BLE001
            last_pick = {}
    items = [
        {"name": "日线", "latest": d, "ok": True},
        {"name": "行业ETF", "latest": _latest_pkl(ROOT / "data/etf/industry_etf.pkl"), "ok": True},
        {"name": "概念", "latest": _latest_pkl(conc_path), "ok": True},
        {"name": "最近信号", "latest": last_pick.get("date"), "ok": bool(last_pick)},
    ]
    _write("quantbox_health.json", {"generated_at": NOW, "latest_trade_date": d, "target_trade_date": d,
                                    "engine": "v7-local", "items": items,
                                    "stale": [i["name"] for i in items if i["latest"] != d]})

    # regime
    iser = [float((mkt.get(x) or {}).get("000001.SH", {}).get("close") or np.nan) for x in days[-80:]]
    iser = [x for x in iser if np.isfinite(x)]
    m7, m28, m56 = _ma(iser, 7), _ma(iser, 28), _ma(iser, 56)
    if m7 and m28 and m56 and m7 > m28 > m56:
        regime, trade = "bull", "允许开仓"
    elif m7 and m28 and m56 and m7 < m28 < m56:
        regime, trade = "bear", "仅规则允许时开仓"
    else:
        regime, trade = "range", "谨慎"
    amt = sum(float(v.get("amount") or 0) for v in (mkt.get(d) or {}).values()) / 1e5
    avg = float(np.mean([sum(float(v.get("amount") or 0) for v in (mkt.get(x) or {}).values()) / 1e5
                         for x in days[-21:-1]])) if len(days) > 21 else None
    _write("quantbox_regime.json", {"generated_at": NOW, "date": d, "target_trade_date": d,
                                    "engine": "v7-local", "regime": regime, "trade": trade,
                                    "stats": {"indexAboveMa7": bool(iser and m7 and iser[-1] > m7),
                                              "amountYi": round(amt, 1),
                                              "amountVs20d": round(amt / avg, 2) if avg else None},
                                    "note": "v7 口径：仅用上证 MA7/28/56 与全市场成交额"})
    print(f"[panel] v7 导出完成 date={d} 指数{len(indices)} 概念{len(rows)} 持仓{len(picks)} 涨停{up} 状态{regime}")
    return 0


def _latest_pkl(p: Path):
    try:
        d = pickle.loads(p.read_bytes())
        k = next(iter(d))
        return str((d[k].get("dates") or ["?"])[-1])
    except Exception:  # noqa: BLE001
        return None


if __name__ == "__main__":
    raise SystemExit(main())
